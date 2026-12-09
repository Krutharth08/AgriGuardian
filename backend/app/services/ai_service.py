"""Lazy handle to the AI inference service.

`service` behaves like backend.app.services.ai_inference.service, but importing this module does not import
torch. The real module (and torch) is imported on the first attribute access, i.e. when a route actually needs
the models (analysis, readiness, admin model status). Every access is forwarded to the live object, so patches
applied to ai_inference.service in tests are honoured.
"""
from __future__ import annotations

import importlib


class _LazyService:
    # No __slots__: tests patch attributes on this handle (e.g. analyze), which then shadow the forwarded ones.

    @staticmethod
    def _target():
        return importlib.import_module("backend.app.services.ai_inference").service

    def __getattr__(self, name):
        return getattr(self._target(), name)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "<lazy AIInferenceService>"


service = _LazyService()
