"""Startup-loaded adapters for the frozen AgriGuardian V2 and V2.1 models."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

import torch
import torch.nn as nn
from PIL import Image
from torchvision import models, transforms

from models.vision.v2_1.inference import V21ConditionClassifier


ROOT = Path(__file__).resolve().parents[3]
HEALTH_CHECKPOINT = Path(os.getenv(
    "AGRIGUARDIAN_HEALTH_CHECKPOINT",
    str(ROOT / "models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth"),
))
CONDITION_CHECKPOINT = Path(os.getenv(
    "AGRIGUARDIAN_CONDITION_CHECKPOINT",
    str(ROOT / "models/vision/v2_1/D/convnext_tiny/best.pth"),
))
HEALTH_VERSION = "V2"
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
        try:
            checkpoint = torch.load(HEALTH_CHECKPOINT, map_location="cpu", weights_only=False)
            self.health_classes = list(checkpoint["classes"])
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
                CONDITION_CHECKPOINT, device=self.device
            )
            self.status.condition_classifier = "ready"
        except Exception as exc:
            self.status.condition_error = f"{type(exc).__name__}: {exc}"
            self.condition_classifier = None

    @torch.inference_mode()
    def analyze(self, image: Image.Image) -> dict:
        if self.health_model is None:
            raise RuntimeError(f"Health Gate unavailable: {self.status.health_error or 'not loaded'}")

        started = time.perf_counter()
        tensor = self.health_transform(image.convert("RGB")).unsqueeze(0).to(self.device)
        probabilities = torch.softmax(self.health_model(tensor), dim=1)[0]
        confidence, class_index = probabilities.max(dim=0)
        health_label = self.health_classes[int(class_index)]
        health_confidence = float(confidence.item())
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
            "model_version": "V2 + V2.1" if classifier_used else HEALTH_VERSION,
            "inference_ms": round((time.perf_counter() - started) * 1000, 2),
            "device": str(self.device),
            "condition_classifier_used": classifier_used,
            "abstained": health_status == "uncertain" or (classifier_used and condition is None),
        }

    def readiness(self) -> dict:
        return {
            "api": "ok",
            "models": {
                "health_gate": self.status.health_gate,
                "condition_classifier": self.status.condition_classifier,
            },
            "device": self.status.device,
            "cuda_available": self.status.cuda_available,
            "cuda_device": self.status.cuda_device,
        }


service = AIInferenceService()
