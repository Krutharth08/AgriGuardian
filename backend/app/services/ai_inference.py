"""Startup-loaded adapters for the frozen AgriGuardian V2 and V2.1 models."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import torch
import torch.nn as nn
from PIL import Image
from torchvision import models, transforms

from backend.app.services import storage
from models.vision.v2_1.inference import V21ConditionClassifier


ROOT = Path(__file__).resolve().parents[3]


def _checkpoint_path(variable: str, default: str) -> Path:
    """Checkpoint override from the environment; relative paths are resolved from the repository root."""
    path = Path(os.getenv(variable) or default)
    return path if path.is_absolute() else ROOT / path


# Defaults are the production models. The fine-tuned v3 condition model can be enabled with
# AGRIGUARDIAN_CONDITION_CHECKPOINT=models/vision/v3_finetuned/condition_classifier/best.pth
HEALTH_CHECKPOINT = _checkpoint_path(
    "AGRIGUARDIAN_HEALTH_CHECKPOINT", "models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth")
CONDITION_CHECKPOINT = _checkpoint_path(
    "AGRIGUARDIAN_CONDITION_CHECKPOINT", "models/vision/v2_1/D/convnext_tiny/best.pth")
# Optional crop check. Loaded only when its evaluation file says it met the pre-registered release bar.
CROP_VALIDATOR_CHECKPOINT = _checkpoint_path(
    "AGRIGUARDIAN_CROP_VALIDATOR_CHECKPOINT", "models/vision/crop_validator/v1/best.pth")
CROP_MIN_CONFIDENCE = float(os.getenv("AGRIGUARDIAN_CROP_MIN_CONFIDENCE", "0.80"))
HEALTH_VERSION = "V2"      # fallback when a checkpoint has no agriguardian_version tag
CONDITION_VERSION = "V2.1"
HEALTH_MIN_CONFIDENCE = float(os.getenv("AGRIGUARDIAN_HEALTH_MIN_CONFIDENCE", "0.70"))
CONDITION_MIN_CONFIDENCE = float(os.getenv("AGRIGUARDIAN_CONDITION_MIN_CONFIDENCE", "0.70"))
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


@dataclass
class ModelStatus:
    health_gate: str = "unavailable"
    condition_classifier: str = "unavailable"
    health_error: str | None = None
    condition_error: str | None = None
    crop_validator: str = "unavailable"
    crop_validator_error: str | None = None
    device: str = "cpu"
    cuda_available: bool = False
    cuda_device: str | None = None


class AIInferenceService:
    """Loads each checkpoint once and runs a health-gated condition prediction."""

    def __init__(self) -> None:
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.health_model: nn.Module | None = None
        self.health_classes: list[str] = []
        self.condition_classifier: V21ConditionClassifier | None = None
        self.health_version = HEALTH_VERSION
        self.condition_version = CONDITION_VERSION
        self.crop_model: nn.Module | None = None
        self.crop_classes: list[str] = []
        self.crop_version: str | None = None
        self._load_lock = threading.Lock()
        self.status = ModelStatus(
            device=str(self.device),
            cuda_available=torch.cuda.is_available(),
            cuda_device=torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        )
        self.health_transform = transforms.Compose([
            transforms.Resize(256),
            transforms.CenterCrop(224),
            transforms.ToTensor(),
            transforms.Normalize(MEAN, STD),
        ])

    def load(self) -> None:
        if self.status.health_gate == "ready" and self.status.condition_classifier == "ready":
            return
        # One load per process even when several requests or job threads ask at once (lazy loading on Vercel).
        with self._load_lock:
            if self.status.health_gate == "ready" and self.status.condition_classifier == "ready":
                return
            self._load_models()

    def _load_models(self) -> None:
        try:
            # AGRIGUARDIAN_MODEL_SOURCE=blob: fetch the checkpoint from private Blob storage once per instance.
            checkpoint = torch.load(storage.ensure_model_file(HEALTH_CHECKPOINT), map_location="cpu", weights_only=True)
            self.health_classes = list(checkpoint["classes"])
            self.health_version = str(checkpoint.get("agriguardian_version") or HEALTH_VERSION)
            if self.health_classes != ["Healthy", "Unhealthy"]:
                raise ValueError(f"Unexpected Health Gate classes: {self.health_classes}")
            model = models.efficientnet_b0(weights=None)
            model.classifier[1] = nn.Linear(model.classifier[1].in_features, len(self.health_classes))
            model.load_state_dict(checkpoint["model_state_dict"])
            self.health_model = model.to(self.device).eval()
            self.status.health_gate = "ready"
        except Exception as exc:
            self.status.health_error = f"{type(exc).__name__}: {exc}"
            self.health_model = None

        try:
            self.condition_classifier = V21ConditionClassifier(
                storage.ensure_model_file(CONDITION_CHECKPOINT), device=self.device
            )
            self.condition_version = self.condition_classifier.version
            self.status.condition_classifier = "ready"
        except Exception as exc:
            self.status.condition_error = f"{type(exc).__name__}: {exc}"
            self.condition_classifier = None

        self._load_crop_validator()

    def _load_crop_validator(self) -> None:
        """Optional: a missing or below-bar crop validator never blocks analyses."""
        try:
            evaluation = CROP_VALIDATOR_CHECKPOINT.with_name("evaluation.json")
            if not CROP_VALIDATOR_CHECKPOINT.is_file() or not evaluation.is_file():
                self.status.crop_validator = "unavailable"
                return
            if not json.loads(evaluation.read_text(encoding="utf-8")).get("releasable"):
                self.status.crop_validator = "disabled_below_release_bar"
                return
            checkpoint = torch.load(CROP_VALIDATOR_CHECKPOINT, map_location="cpu", weights_only=True)
            classes = list(checkpoint["classes"])
            model = models.efficientnet_b0(weights=None)
            model.classifier[1] = nn.Linear(model.classifier[1].in_features, len(classes))
            model.load_state_dict(checkpoint["model_state_dict"])
            self.crop_model, self.crop_classes = model.to(self.device).eval(), classes
            self.crop_version = str(checkpoint.get("agriguardian_version") or "CV1")
            self.status.crop_validator = "ready"
        except Exception as exc:
            self.crop_model = None
            self.status.crop_validator = "unavailable"
            self.status.crop_validator_error = f"{type(exc).__name__}: {exc}"

    def _crop_check(self, tensor: torch.Tensor, expected_crop: str | None) -> dict | None:
        if self.crop_model is None:
            return None
        probabilities = torch.softmax(self.crop_model(tensor), dim=1)[0]
        confidence, index = probabilities.max(dim=0)
        predicted, confidence = self.crop_classes[int(index)], float(confidence.item())
        expected_class = None
        if expected_crop:
            named = {name.lower(): name for name in self.crop_classes if name != "Other"}
            expected_class = named.get(expected_crop.strip().lower(), "Other")
        if expected_class is None or confidence < CROP_MIN_CONFIDENCE:
            matches = None  # nothing to compare, or the model is not confident enough to say
        else:
            matches = predicted == expected_class
        return {"predicted_crop": predicted, "confidence": confidence, "expected_crop": expected_crop,
                "matches": matches, "model_version": self.crop_version}

    @torch.inference_mode()
    def analyze(self, image: Image.Image, expected_crop: str | None = None) -> dict:
        if self.health_model is None:
            raise RuntimeError(f"Health Gate unavailable: {self.status.health_error or 'not loaded'}")

        started = time.perf_counter()
        tensor = self.health_transform(image.convert("RGB")).unsqueeze(0).to(self.device)
        probabilities = torch.softmax(self.health_model(tensor), dim=1)[0]
        confidence, class_index = probabilities.max(dim=0)
        health_label = self.health_classes[int(class_index)]
        health_confidence = float(confidence.item())
        crop_check = self._crop_check(tensor, expected_crop)
        if health_confidence < HEALTH_MIN_CONFIDENCE:
            health_status = "uncertain"
        else:
            health_status = "healthy" if health_label == "Healthy" else "unhealthy"

        top_predictions: list[dict[str, float | str]] = []
        condition: str | None = None
        condition_confidence: float | None = None
        classifier_used = False
        if health_status == "unhealthy":
            if self.condition_classifier is None:
                raise RuntimeError(
                    "Condition classifier unavailable: "
                    f"{self.status.condition_error or 'not loaded'}"
                )
            classifier_used = True
            top_predictions = self.condition_classifier.predict_image_topk(image, k=3)
            if top_predictions and float(top_predictions[0]["confidence"]) >= CONDITION_MIN_CONFIDENCE:
                condition = str(top_predictions[0]["condition"])
                condition_confidence = float(top_predictions[0]["confidence"])

        return {
            "health_status": health_status,
            "health_confidence": health_confidence,
            "condition": condition,
            "confidence": condition_confidence,
            "top_predictions": top_predictions,
            "model_name": "EfficientNet-B0 + ConvNeXt-Tiny" if classifier_used else "EfficientNet-B0 Health Gate",
            "model_version": f"{self.health_version} + {self.condition_version}" if classifier_used else self.health_version,
            "inference_ms": round((time.perf_counter() - started) * 1000, 2),
            "device": str(self.device),
            "condition_classifier_used": classifier_used,
            "abstained": health_status == "uncertain" or (classifier_used and condition is None),
            "crop_check": crop_check,
        }

    def readiness(self) -> dict:
        return {
            "api": "ok",
            "models": {
                "health_gate": self.status.health_gate,
                "condition_classifier": self.status.condition_classifier,
            },
            "optional_models": {"crop_validator": self.status.crop_validator},
            "device": self.status.device,
            "cuda_available": self.status.cuda_available,
            "cuda_device": self.status.cuda_device,
        }


service = AIInferenceService()
