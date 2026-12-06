"""Top-k inference for the experimentally improved V2.1 ConvNeXt-Tiny model.

Confidence values are uncalibrated softmax probabilities. This module does not
make treatment or agronomic recommendations.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import torch
import torch.nn as nn
from PIL import Image
from torchvision import models, transforms


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CHECKPOINT = ROOT / "models/vision/v2_1/D/convnext_tiny/best.pth"
IMAGE_SIZE = 224
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


class _ConvNeXtConditionModel(nn.Module):
    def __init__(self, class_count: int):
        super().__init__()
        self.backbone = models.convnext_tiny(weights=None)
        width = self.backbone.classifier[2].in_features
        self.backbone.classifier = nn.Identity()
        self.condition_head = nn.Linear(width, class_count)

    def forward(self, images: torch.Tensor) -> torch.Tensor:
        features = self.backbone(images)
        if features.ndim > 2:
            features = torch.flatten(features, 1)
        return self.condition_head(features)


class V21ConditionClassifier:
    def __init__(self, checkpoint: str | Path = DEFAULT_CHECKPOINT,
                 device: str | torch.device | None = None):
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        checkpoint = Path(checkpoint)
        if not checkpoint.is_absolute():
            checkpoint = ROOT / checkpoint
        if not checkpoint.is_file():
            raise FileNotFoundError(
                f"V2.1 D checkpoint not found: {checkpoint}. "
                "Run the reproduction command in docs/ml/v2_1_results.md first."
            )
        # Tensors and primitives only: a checkpoint can never run code when it is loaded (security review D-08).
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        self.class_names = list(state["class_names"])
        # V3 checkpoints carry their own version tag; the original D checkpoint has none.
        self.version = str(state.get("agriguardian_version") or "V2.1")
        self.checkpoint_path = checkpoint
        if state.get("backbone") != "convnext_tiny" or state.get("auxiliary"):
            raise ValueError("Checkpoint is not the expected standalone D ConvNeXt-Tiny model.")
        self.model = _ConvNeXtConditionModel(len(self.class_names))
        self.model.load_state_dict(state["model_state_dict"])
        self.model.to(self.device).eval()
        self.transform = transforms.Compose([
            transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
            transforms.ToTensor(),
            transforms.Normalize(MEAN, STD),
        ])

    @torch.inference_mode()
    def predict_topk(self, image: str | Path, k: int = 5) -> list[dict[str, float | str]]:
        image_path = Path(image)
        if not image_path.is_file():
            raise FileNotFoundError(image_path)
        with Image.open(image_path) as opened:
            return self.predict_image_topk(opened, k)

    @torch.inference_mode()
    def predict_image_topk(self, image: Image.Image, k: int = 5) -> list[dict[str, float | str]]:
        if k < 1:
            raise ValueError("k must be at least 1")
        tensor = self.transform(image.convert("RGB")).unsqueeze(0).to(self.device)
        probabilities = torch.softmax(self.model(tensor), dim=1)[0]
        values, indices = probabilities.topk(min(k, len(self.class_names)))
        return [
            {"condition": self.class_names[int(index)], "confidence": float(value)}
            for value, index in zip(values.cpu(), indices.cpu())
        ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    classifier = V21ConditionClassifier(args.checkpoint)
    for result in classifier.predict_topk(args.image, args.top_k):
        print(f"{result['condition']}: {result['confidence']:.4f}")


if __name__ == "__main__":
    main()
