"""Tenant-scoped repositories for immutable FX rates and translation snapshots."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import ConflictError
from app.db.models.fx import FxRate, FxTranslationSnapshot
from app.db.models.rag import ClientAccessGrant
from app.repositories.base import TenantScopedRepository


class FxRepository(TenantScopedRepository[FxRate]):
    """Persists and queries immutable FX rates and translation provenance snapshots."""

    model = FxRate

    def create_rate(
        self,
        *,
        from_currency: str,
        to_currency: str,
        exchange_rate: Decimal,
        rate_source: str,
        rate_type: str,
        effective_at: datetime,
        created_by_membership_id: uuid.UUID,
        notes: str | None = None,
    ) -> FxRate:
        rate = FxRate(
            firm_id=self.firm_id,
            from_currency=from_currency,
            to_currency=to_currency,
            exchange_rate=exchange_rate,
            rate_source=rate_source.strip(),
            rate_type=rate_type,
            effective_at=effective_at,
            created_by_membership_id=created_by_membership_id,
            notes=notes.strip() if notes else None,
        )
        self.session.add(rate)
        try:
            self.session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                "An immutable FX rate already exists for this currency pair, source, type, and timestamp"
            ) from exc
        return rate

    def get_rate_by_id(self, fx_rate_id: uuid.UUID) -> FxRate | None:
        stmt = select(FxRate).where(
            FxRate.firm_id == self.firm_id, FxRate.id == fx_rate_id
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_rates(
        self,
        *,
        from_currency: str | None = None,
        to_currency: str | None = None,
        rate_source: str | None = None,
        rate_type: str | None = None,
        as_of: datetime | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[FxRate], int]:
        stmt = select(FxRate).where(FxRate.firm_id == self.firm_id)
        if from_currency is not None:
            stmt = stmt.where(FxRate.from_currency == from_currency)
        if to_currency is not None:
            stmt = stmt.where(FxRate.to_currency == to_currency)
        if rate_source is not None:
            stmt = stmt.where(FxRate.rate_source == rate_source.strip())
        if rate_type is not None:
            stmt = stmt.where(FxRate.rate_type == rate_type)
        if as_of is not None:
            stmt = stmt.where(FxRate.effective_at <= as_of)

        total = int(
            self.session.execute(
                select(func.count()).select_from(stmt.subquery())
            ).scalar_one()
        )
        rows = list(
            self.session.execute(
                stmt.order_by(FxRate.effective_at.desc(), FxRate.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return rows, total

    def list_candidate_rates(
        self,
        *,
        from_currency: str,
        to_currency: str,
        as_of: datetime,
        rate_source: str | None = None,
        rate_type: str | None = None,
        allow_inverse: bool = True,
    ) -> list[FxRate]:
        pair_filter = (
            (FxRate.from_currency == from_currency) & (FxRate.to_currency == to_currency)
        )
        if allow_inverse:
            pair_filter = or_(
                pair_filter,
                (FxRate.from_currency == to_currency)
                & (FxRate.to_currency == from_currency),
            )
        stmt = select(FxRate).where(
            FxRate.firm_id == self.firm_id,
            pair_filter,
            FxRate.effective_at <= as_of,
        )
        if rate_source is not None:
            stmt = stmt.where(FxRate.rate_source == rate_source.strip())
        if rate_type is not None:
            stmt = stmt.where(FxRate.rate_type == rate_type)

        return list(
            self.session.execute(
                stmt.order_by(FxRate.effective_at.desc(), FxRate.created_at.desc())
            )
            .scalars()
            .all()
        )

    def create_snapshot(
        self,
        *,
        client_id: uuid.UUID | None,
        source_object_type: str,
        source_object_id: uuid.UUID,
        original_amount: Decimal,
        original_currency: str,
        target_currency: str,
        target_scope: str,
        fx_rate_id: uuid.UUID,
        applied_rate: Decimal,
        conversion_direction: str,
        rate_source: str,
        rate_type: str,
        rate_effective_at: datetime,
        converted_amount: Decimal,
        conversion_purpose: str,
        is_revaluation: bool,
        supersedes_snapshot_id: uuid.UUID | None,
        created_by_membership_id: uuid.UUID,
    ) -> FxTranslationSnapshot:
        snap = FxTranslationSnapshot(
            firm_id=self.firm_id,
            client_id=client_id,
            source_object_type=source_object_type,
            source_object_id=source_object_id,
            original_amount=original_amount,
            original_currency=original_currency,
            target_currency=target_currency,
            target_scope=target_scope,
            fx_rate_id=fx_rate_id,
            applied_rate=applied_rate,
            conversion_direction=conversion_direction,
            rate_source=rate_source,
            rate_type=rate_type,
            rate_effective_at=rate_effective_at,
            converted_amount=converted_amount,
            conversion_purpose=conversion_purpose.strip(),
            is_revaluation=is_revaluation,
            supersedes_snapshot_id=supersedes_snapshot_id,
            created_by_membership_id=created_by_membership_id,
        )
        self.session.add(snap)
        try:
            self.session.flush()
        except IntegrityError as exc:
            err_msg = str(exc.orig or exc)
            if "uq_fxsnap_linear_supersession" in err_msg:
                raise ConflictError(
                    "Snapshot has already been superseded by an existing revaluation; linear revaluation chains cannot branch"
                ) from exc
            if "uq_fxsnap_initial_once" in err_msg:
                raise ConflictError(
                    "Initial FX translation snapshot already exists for this object, scope, and target currency"
                ) from exc
            raise ConflictError(
                "FX translation snapshot violates database uniqueness or integrity constraints"
            ) from exc
        return snap

    def get_snapshot_by_id(
        self, snapshot_id: uuid.UUID
    ) -> FxTranslationSnapshot | None:
        stmt = select(FxTranslationSnapshot).where(
            FxTranslationSnapshot.firm_id == self.firm_id,
            FxTranslationSnapshot.id == snapshot_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_snapshot_by_supersedes_id(
        self, supersedes_snapshot_id: uuid.UUID
    ) -> FxTranslationSnapshot | None:
        stmt = select(FxTranslationSnapshot).where(
            FxTranslationSnapshot.firm_id == self.firm_id,
            FxTranslationSnapshot.supersedes_snapshot_id == supersedes_snapshot_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_latest_snapshot_for_source(
        self,
        *,
        source_object_type: str,
        source_object_id: uuid.UUID,
        target_currency: str,
        target_scope: str,
    ) -> FxTranslationSnapshot | None:
        stmt = (
            select(FxTranslationSnapshot)
            .where(
                FxTranslationSnapshot.firm_id == self.firm_id,
                FxTranslationSnapshot.source_object_type == source_object_type,
                FxTranslationSnapshot.source_object_id == source_object_id,
                FxTranslationSnapshot.target_currency == target_currency,
                FxTranslationSnapshot.target_scope == target_scope,
            )
            .order_by(FxTranslationSnapshot.created_at.desc())
            .limit(1)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_snapshots(
        self,
        *,
        source_object_type: str | None = None,
        source_object_id: uuid.UUID | None = None,
        client_id: uuid.UUID | None = None,
        target_currency: str | None = None,
        enforce_client_grants: bool = False,
        actor_membership_id: uuid.UUID | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[FxTranslationSnapshot], int]:
        stmt = select(FxTranslationSnapshot).where(
            FxTranslationSnapshot.firm_id == self.firm_id
        )
        if source_object_type is not None:
            stmt = stmt.where(
                FxTranslationSnapshot.source_object_type == source_object_type
            )
        if source_object_id is not None:
            stmt = stmt.where(FxTranslationSnapshot.source_object_id == source_object_id)
        if client_id is not None:
            stmt = stmt.where(FxTranslationSnapshot.client_id == client_id)
        if target_currency is not None:
            stmt = stmt.where(FxTranslationSnapshot.target_currency == target_currency)
        if enforce_client_grants:
            if actor_membership_id is None:
                return [], 0
            grant_exists = (
                select(ClientAccessGrant.id)
                .where(
                    ClientAccessGrant.firm_id == self.firm_id,
                    ClientAccessGrant.membership_id == actor_membership_id,
                    ClientAccessGrant.client_id == FxTranslationSnapshot.client_id,
                )
                .exists()
            )
            stmt = stmt.where(
                or_(
                    FxTranslationSnapshot.client_id.is_(None),
                    grant_exists,
                )
            )

        total = int(
            self.session.execute(
                select(func.count()).select_from(stmt.subquery())
            ).scalar_one()
        )
        rows = list(
            self.session.execute(
                stmt.order_by(FxTranslationSnapshot.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return rows, total
