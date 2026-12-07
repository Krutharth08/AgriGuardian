"""AgriGuardian v4 vision model: one BioCLIP (ViT-B/16) image encoder, three heads.

Heads: crop (which crop is in the photo), health (Healthy/Unhealthy) and condition (disease or
pest). One forward pass answers all three. The same module is used for training
(scripts/v4/train_v4.py) and for inference (backend/app/services/v4_inference.py).

The checkpoint stores the full image-encoder weights, so inference never downloads BioCLIP:
the architecture is built from open_clip's "ViT-B-16" config without pretrained weights and the
saved state dict is loaded into it. Checkpoints load with torch.load(weights_only=True).
"""
from __future__ import annotations

from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F

ARCH = "ViT-B-16"
BIOCLIP_HUB = "hf-hub:imageomics/bioclip"
IMAGE_SIZE = 224
# OpenAI CLIP normalisation, which BioCLIP keeps.
MEAN = (0.48145466, 0.4578275, 0.40821073)
STD = (0.26862954, 0.26130258, 0.27577711)


class Head(nn.Module):
    def __init__(self, width: int, n_classes: int, dropout: float = 0.1):
        super().__init__()
        self.norm = nn.LayerNorm(width)
        self.drop = nn.Dropout(dropout)
        self.fc = nn.Linear(width, n_classes)

    def forward(self, x):
        return self.fc(self.drop(self.norm(x)))


class AgriGuardianV4(nn.Module):
    def __init__(self, visual: nn.Module, width: int, n_crops: int, n_conditions: int):
        super().__init__()
        self.visual = visual
        self.crop_head = Head(width, n_crops)
        self.health_head = Head(width, 2)
        self.condition_head = Head(width, n_conditions)

    def features(self, images):
        return self.visual(images)

    def forward(self, images):
        z = self.features(images)
        return {"crop": self.crop_head(z), "health": self.health_head(z), "condition": self.condition_head(z)}


def uses_quick_gelu(module: nn.Module) -> bool:
    return any(m.__class__.__name__ == "QuickGELU" for m in module.modules())


def build(n_crops: int, n_conditions: int, pretrained: bool = True, quick_gelu: bool = False):
    """Returns (model, full_clip_or_None). full_clip (with the text tower) is only for zero-shot baselines.
    quick_gelu must match the weights: BioCLIP's hub config decides it when pretrained, and save() records it so
    load() rebuilds the same activation (the state dict alone cannot tell, since activations have no weights)."""
    import open_clip

    if pretrained:
        clip, _, _ = open_clip.create_model_and_transforms(BIOCLIP_HUB)
    else:
        clip = open_clip.create_model(ARCH, pretrained=None, force_quick_gelu=quick_gelu)
    visual = clip.visual
    width = visual.output_dim
    model = AgriGuardianV4(visual, width, n_crops, n_conditions)
    return model, (clip if pretrained else None)


def save(model: AgriGuardianV4, path: Path, classes: dict, meta: dict, half: bool = True) -> None:
    state = {k: (v.half() if half and v.is_floating_point() else v) for k, v in model.state_dict().items()}
    torch.save({"format": "agriguardian-v4", "arch": ARCH, "quick_gelu": uses_quick_gelu(model.visual),
                "state_dict": state, "classes": classes,
                "meta": meta, "image_size": IMAGE_SIZE, "mean": MEAN, "std": STD}, path)


def load(path: Path, device: str | torch.device = "cpu") -> tuple[AgriGuardianV4, dict]:
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    if checkpoint.get("format") != "agriguardian-v4":
        raise ValueError(f"{path} is not an AgriGuardian v4 checkpoint")
    classes = checkpoint["classes"]
    model, _ = build(len(classes["crop"]), len(classes["condition"]), pretrained=False,
                     quick_gelu=bool(checkpoint.get("quick_gelu")))
    model.load_state_dict({k: v.float() if v.is_floating_point() else v for k, v in checkpoint["state_dict"].items()})
    model.to(device).eval()
    return model, checkpoint


def eval_transform():
    from torchvision import transforms
    return transforms.Compose([transforms.Resize(IMAGE_SIZE, interpolation=transforms.InterpolationMode.BICUBIC),
                               transforms.CenterCrop(IMAGE_SIZE), transforms.ToTensor(), transforms.Normalize(MEAN, STD)])


def train_transform():
    from torchvision import transforms
    return transforms.Compose([
        transforms.RandomResizedCrop(IMAGE_SIZE, scale=(0.5, 1.0), interpolation=transforms.InterpolationMode.BICUBIC),
        transforms.RandomHorizontalFlip(), transforms.RandomVerticalFlip(0.2), transforms.RandomRotation(15),
        transforms.ColorJitter(0.25, 0.25, 0.2, 0.03), transforms.RandomGrayscale(0.02),
        transforms.ToTensor(), transforms.Normalize(MEAN, STD)])


@torch.inference_mode()
def predict_probs(model: AgriGuardianV4, batch: torch.Tensor) -> dict[str, torch.Tensor]:
    out = model(batch)
    return {k: F.softmax(v.float(), dim=-1) for k, v in out.items()}
