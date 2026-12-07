"""Application service for the optional local learning memory."""

from __future__ import annotations

from volleycuts.learning.features import CATEGORY_LABELS, FEATURE_VERSION
from volleycuts.learning.model import ModelError, train_model
from volleycuts.learning.repository import LearningError, LearningRepository, MINIMUM


class LearningService:
    def __init__(self, repository: LearningRepository):
        self.repo = repository

    def record_review(self, clip_id, decision, **options):
        return self.repo.record_review(clip_id, decision, **options)

    def examples_for(self, clip_ids):
        return self.repo.examples_for(clip_ids)

    def status(self):
        readiness = self.repo.readiness()
        active = self.repo.active_model()
        latest = self.repo.latest_model()
        models = self.repo.models(12)
        comparison = None
        if active:
            comparison = {
                "model_id": active["model_id"],
                "version": active["version"],
                "metrics": active["metrics"],
            }
        elif latest:
            comparison = {
                "model_id": latest["model_id"],
                "version": latest["version"],
                "metrics": latest["metrics"],
            }
        return {
            "feature_version": FEATURE_VERSION,
            "readiness": readiness,
            "stats": self.repo.stats(),
            "categories": self.repo.categories(),
            "category_labels": dict(CATEGORY_LABELS),
            "active": active,
            "latest": latest,
            "models": models,
            "comparison": comparison,
            "recent": self.repo.history(12),
            "state": self.repo.state(),
            "minimum": dict(MINIMUM),
        }

    def _require_ready(self):
        readiness = self.repo.readiness()
        if not readiness["ready"]:
            raise LearningError(
                "insufficient_examples",
                "São necessários ao menos 8 aprovados, 8 rejeitados e 3 VODs "
                "diferentes, todos com sinais da versão 2.",
            )
        return readiness

    def train(self):
        self._require_ready()
        examples = self.repo.eligible_examples()
        try:
            model = train_model(examples)
        except ModelError as error:
            raise LearningError(error.category, str(error)) from None
        registered = self.repo.register_model(model)
        self.repo.message(
            "Modelo treinado e comparado por VOD; ative somente após revisar as métricas."
        )
        return registered

    def activate(self, model_id=None):
        self._require_ready()
        model = self.repo.model(model_id) if model_id else self.repo.latest_model()
        if model is None:
            raise LearningError("model_not_found", "Nenhum modelo treinado está disponível.")
        recommendation = (model.get("metrics") or {}).get("recommendation")
        if recommendation != "READY":
            raise LearningError(
                "model_not_recommended",
                "Este modelo não foi considerado igual ou superior ao baseline. "
                "Adicione avaliações e treine novamente.",
            )
        return self.repo.activate_model(model["model_id"])

    def revert(self):
        return self.repo.revert_model()

    def snapshot_model(self):
        """Freeze the active model so a running VOD never changes mid-analysis."""
        active = self.repo.active_model()
        if not active:
            return None
        return {
            "model_id": active["model_id"],
            "version": active["version"],
            "params": active["params"],
        }

    def annotate_rally(self, clip_id, offset_seconds, *, kind="MISSED_RALLY", note=None):
        return self.repo.annotate_rally(
            clip_id, offset_seconds, kind=kind, note=note
        )
