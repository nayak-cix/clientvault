"""Tenant-scoped repository for configurable IAS 21 entity FX accounting policies."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select

from app.db.models.accounting import EntityFxPolicy
from app.repositories.base import TenantScopedRepository


class FxPolicyRepository(TenantScopedRepository[EntityFxPolicy]):
    """Manages active firm-default and client-override FX accounting policies."""

    model = EntityFxPolicy

    def get_firm_default(self, *, for_update: bool = False) -> EntityFxPolicy | None:
        stmt = select(EntityFxPolicy).where(
            EntityFxPolicy.firm_id == self.firm_id,
            EntityFxPolicy.client_id.is_(None),
            EntityFxPolicy.is_active.is_(True),
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def get_client_override(
        self, client_id: uuid.UUID, *, for_update: bool = False
    ) -> EntityFxPolicy | None:
        stmt = select(EntityFxPolicy).where(
            EntityFxPolicy.firm_id == self.firm_id,
            EntityFxPolicy.client_id == client_id,
            EntityFxPolicy.is_active.is_(True),
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def get_effective_policy(self, client_id: uuid.UUID | None) -> EntityFxPolicy | None:
        """Return active client override if present, otherwise firm default."""
        if client_id is not None:
            client_policy = self.get_client_override(client_id)
            if client_policy is not None:
                return client_policy
        return self.get_firm_default()

    def create_policy(
        self,
        *,
        client_id: uuid.UUID | None,
        allow_legacy_single_sided_posting: bool,
        revaluation_reversal_policy: str,
        non_monetary_fx_oci_enabled: bool,
        spot_rate_max_age_hours: int | None,
        closing_rate_max_age_hours: int | None,
        preferred_rate_source: str | None,
        allow_inverse_rates: bool,
        allow_cross_currency_gl_posting: bool,
        rounding_policy: str,
        max_rounding_residual_abs: Decimal | None,
        require_revaluation_before_close: bool,
        auto_post_requires_approval: bool,
        income_expense_translation_method: str,
        hyperinflation_flag: bool,
        default_unrealized_fx_gl_account_id: uuid.UUID | None,
        default_realized_fx_gl_account_id: uuid.UUID | None,
        default_oci_translation_gl_account_id: uuid.UUID | None,
        default_oci_non_monetary_gl_account_id: uuid.UUID | None,
        default_rounding_gl_account_id: uuid.UUID | None,
        updated_by_membership_id: uuid.UUID,
    ) -> EntityFxPolicy:
        policy = EntityFxPolicy(
            firm_id=self.firm_id,
            client_id=client_id,
            version=1,
            is_active=True,
            allow_legacy_single_sided_posting=allow_legacy_single_sided_posting,
            revaluation_reversal_policy=revaluation_reversal_policy,
            non_monetary_fx_oci_enabled=non_monetary_fx_oci_enabled,
            spot_rate_max_age_hours=spot_rate_max_age_hours,
            closing_rate_max_age_hours=closing_rate_max_age_hours,
            preferred_rate_source=(
                preferred_rate_source.strip() if preferred_rate_source else None
            ),
            allow_inverse_rates=allow_inverse_rates,
            allow_cross_currency_gl_posting=allow_cross_currency_gl_posting,
            rounding_policy=rounding_policy,
            max_rounding_residual_abs=max_rounding_residual_abs,
            require_revaluation_before_close=require_revaluation_before_close,
            auto_post_requires_approval=auto_post_requires_approval,
            income_expense_translation_method=income_expense_translation_method,
            hyperinflation_flag=hyperinflation_flag,
            default_unrealized_fx_gl_account_id=default_unrealized_fx_gl_account_id,
            default_realized_fx_gl_account_id=default_realized_fx_gl_account_id,
            default_oci_translation_gl_account_id=default_oci_translation_gl_account_id,
            default_oci_non_monetary_gl_account_id=default_oci_non_monetary_gl_account_id,
            default_rounding_gl_account_id=default_rounding_gl_account_id,
            updated_by_membership_id=updated_by_membership_id,
        )
        self.session.add(policy)
        self.session.flush()
        return policy
