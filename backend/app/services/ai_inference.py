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
# AgriGuardian v4 (BioCLIP encoder with crop / health / condition heads). Each head is switched on only when
# models/vision/v4/evaluation.json says it passed its pre-registered release rule; the others keep using V2/V2.1.
# AGRIGUARDIAN_V4=off disables v4 completely.
V4_CHECKPOINT = _checkpoint_path("AGRIGUARDIAN_V4_CHECKPOINT", "models/vision/v4/agriguardian_v4.pth")
V4_ENABLED = os.getenv("AGRIGUARDIAN_V4", "on").strip().lower() not in {"off", "0", "false", "no"}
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
    v4: str = "unavailable"
    v4_heads: tuple = ()
    v4_error: str | None = None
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
        self.v4_model: nn.Module | None = None
        self.v4_info: dict = {}
        self.v4_transform = None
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
        self._load_v4()

    def _load_v4(self) -> None:
        """Optional: v4 heads that passed their release rule replace the matching V2 answer."""
        try:
            evaluation_path = V4_CHECKPOINT.with_name("evaluation.json")
            if not V4_ENABLED:
                self.status.v4 = "disabled"
                return
            if not evaluation_path.is_file():
                self.status.v4 = "unavailable"
                return
            evaluation = json.loads(evaluation_path.read_text(encoding="utf-8"))
            heads = tuple(name for name, released in (evaluation.get("release") or {}).items() if released)
            if not heads:
                self.status.v4 = "disabled_below_release_bar"
                return
            from models.vision.v4 import model as v4_model  # imports open_clip only when v4 is used

            model, checkpoint = v4_model.load(storage.ensure_model_file(V4_CHECKPOINT), self.device)
            self.v4_model, self.v4_transform = model, v4_model.eval_transform()
            self.v4_info = {"classes": checkpoint["classes"], "calibration": evaluation.get("calibration") or {},
                            "heads": heads, "version": "V4"}
            self.status.v4, self.status.v4_heads = "ready", heads
        except Exception as exc:
            self.v4_model = None
            self.status.v4 = "unavailable"
            self.status.v4_error = f"{type(exc).__name__}: {exc}"

    def _v4_predict(self, image: Image.Image) -> dict | None:
        if self.v4_model is None:
            return None
        tensor = self.v4_transform(image.convert("RGB")).unsqueeze(0).to(self.device)
        logits = self.v4_model(tensor)
        calibration = self.v4_info["calibration"]
        classes = self.v4_info["classes"]

        def probs(head: str) -> torch.Tensor:
            temperature = float((calibration.get(head) or {}).get("temperature") or 1.0)
            return torch.softmax(logits[head][0].float() / temperature, dim=0)

        result = {"heads": self.v4_info["heads"]}
        crop_p = probs("crop")
        top = torch.topk(crop_p, k=min(3, len(classes["crop"])))
        crops = [{"crop": classes["crop"][int(i)], "confidence": float(p)} for p, i in zip(top.values, top.indices)]
        crop_min = float((calibration.get("crop") or {}).get("min_confidence") or 0.6)
        result["crop"] = {"top": crops, "identified": crops[0]["confidence"] >= crop_min and crops[0]["crop"] != "Other",
                          "min_confidence": crop_min}
        health_p = probs("health")
        result["health"] = {"label": "Healthy" if health_p[0] >= health_p[1] else "Unhealthy",
                            "confidence": float(health_p.max())}
        cond_p = probs("condition")
        allowed = None
        if result["crop"]["identified"]:
            allowed = (classes.get("crop_conditions") or {}).get(crops[0]["crop"])
        if allowed:
            mask = torch.tensor([name in allowed for name in classes["condition"]], device=cond_p.device)
            cond_p = torch.where(mask, cond_p, torch.zeros_like(cond_p))
            cond_p = cond_p / cond_p.sum().clamp_min(1e-9)
        top = torch.topk(cond_p, k=min(3, len(classes["condition"])))
        result["condition"] = {
            "top": [{"condition": classes["condition"][int(i)], "confidence": float(p)} for p, i in zip(top.values, top.indices)],
            "min_confidence": float((calibration.get("condition") or {}).get("min_confidence") or CONDITION_MIN_CONFIDENCE),
            "restricted_to_crop": bool(allowed)}
        return result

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
        v4 = self._v4_predict(image)
        heads = v4["heads"] if v4 else ()
        if "health" in heads:
            health_label, health_confidence = v4["health"]["label"], v4["health"]["confidence"]
        else:
            probabilities = torch.softmax(self.health_model(tensor), dim=1)[0]
            confidence, class_index = probabilities.max(dim=0)
            health_label = self.health_classes[int(class_index)]
            health_confidence = float(confidence.item())
        crop_check = self._v4_crop_check(v4, expected_crop) if "crop" in heads else self._crop_check(tensor, expected_crop)
        if health_confidence < HEALTH_MIN_CONFIDENCE:
            health_status = "uncertain"
        else:
            health_status = "healthy" if health_label == "Healthy" else "unhealthy"

        top_predictions: list[dict[str, float | str]] = []
        condition: str | None = None
        condition_confidence: float | None = None
        classifier_used = False
        if health_status == "unhealthy":
            if self.condition_classifier is None and "condition" not in heads:
                raise RuntimeError(
                    "Condition classifier unavailable: "
                    f"{self.status.condition_error or 'not loaded'}"
                )
            classifier_used = True
            if "condition" in heads:
                top_predictions = v4["condition"]["top"]
                threshold = v4["condition"]["min_confidence"]
            else:
                top_predictions = self.condition_classifier.predict_image_topk(image, k=3)
                threshold = CONDITION_MIN_CONFIDENCE
            if top_predictions and float(top_predictions[0]["confidence"]) >= threshold:
                condition = str(top_predictions[0]["condition"])
                condition_confidence = float(top_predictions[0]["confidence"])

        name, version = self._model_label(heads, classifier_used)
        return {
            "health_status": health_status,
            "health_confidence": health_confidence,
            "condition": condition,
            "confidence": condition_confidence,
            "top_predictions": top_predictions,
            "model_name": name,
            "model_version": version,
            "inference_ms": round((time.perf_counter() - started) * 1000, 2),
            "device": str(self.device),
            "condition_classifier_used": classifier_used,
            "abstained": health_status == "uncertain" or (classifier_used and condition is None),
            "crop_check": crop_check,
        }

    def _model_label(self, heads: tuple, classifier_used: bool) -> tuple[str, str]:
        health = ("BioCLIP v4", "V4") if "health" in heads else ("EfficientNet-B0", self.health_version)
        if not classifier_used:
            names, versions = [health[0] + (" Health Gate" if health[1] != "V4" else "")], [health[1]]
        else:
            condition = ("BioCLIP v4", "V4") if "condition" in heads else ("ConvNeXt-Tiny", self.condition_version)
            names = list(dict.fromkeys([health[0], condition[0]]))
            versions = list(dict.fromkeys([health[1], condition[1]]))
        if "crop" in heads and "BioCLIP v4" not in names:
            names.append("BioCLIP v4 crop ID")
            versions.append("V4")
        return " + ".join(names), " + ".join(versions)

    def _v4_crop_check(self, v4: dict, expected_crop: str | None) -> dict:
        crop = v4["crop"]
        best = crop["top"][0]
        predicted = best["crop"] if crop["identified"] else None
        matches = None
        if expected_crop and predicted:
            matches = predicted.lower() == expected_crop.strip().lower()
        return {"predicted_crop": predicted or best["crop"], "confidence": best["confidence"], "identified": crop["identified"],
                "top_crops": crop["top"], "expected_crop": expected_crop, "matches": matches, "model_version": "V4"}

    def readiness(self) -> dict:
        return {
            "api": "ok",
            "models": {
                "health_gate": self.status.health_gate,
                "condition_classifier": self.status.condition_classifier,
            },
            "optional_models": {"crop_validator": self.status.crop_validator, "v4": self.status.v4,
                                "v4_active_heads": list(self.status.v4_heads)},
            "device": self.status.device,
            "cuda_available": self.status.cuda_available,
            "cuda_device": self.status.cuda_device,
        }


service = AIInferenceService()
