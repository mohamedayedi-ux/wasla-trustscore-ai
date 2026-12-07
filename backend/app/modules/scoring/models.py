from uuid import UUID
from sqlalchemy import ForeignKey, Float, String, JSON, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base, IdentityMixin


class FinancialScore(IdentityMixin, Base):
    __tablename__ = "financial_scores"
    __table_args__ = (
        CheckConstraint(
            "financial_score IS NULL OR (financial_score >= 0 AND financial_score <= 100)"
        ),
        CheckConstraint("data_confidence >= 0 AND data_confidence <= 1"),
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    financial_score: Mapped[float | None] = mapped_column(Float)
    data_confidence: Mapped[float] = mapped_column(Float, default=0)
    model_version: Mapped[str] = mapped_column(String(80), default="mock-v1")
    explanations: Mapped[list["ScoreExplanation"]] = relationship(
        back_populates="score", cascade="all, delete-orphan"
    )


class ScoreExplanation(IdentityMixin, Base):
    __tablename__ = "score_explanations"
    score_id: Mapped[UUID] = mapped_column(
        ForeignKey("financial_scores.id", ondelete="CASCADE"), index=True
    )
    factors: Mapped[list | dict] = mapped_column(JSON)
    score: Mapped[FinancialScore] = relationship(back_populates="explanations")
