"""Checkpoint locations, importable without loading PyTorch.

Kept apart from ai_inference.py so that API routes which only need the paths (admin model registry) and the
app start-up do not import torch: on Vercel that import alone added ~3 s to every cold start.
"""
from __future__ import annotations

import os
from pathlib import Path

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
# AgriGuardian v4 (BioCLIP encoder with crop / health / condition heads).
V4_CHECKPOINT = _checkpoint_path("AGRIGUARDIAN_V4_CHECKPOINT", "models/vision/v4/agriguardian_v4.pth")
