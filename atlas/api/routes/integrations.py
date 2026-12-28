"""Operator-authorized diagnostics for external Atlas integrations."""

from fastapi import APIRouter, Depends, Request

from atlas.api.operator_auth import require_operator


router = APIRouter(prefix="/integrations", tags=["integrations"])


def integration_authorized(request: Request) -> None:
    require_operator(request, scope="integration")


@router.post("/afi/test", dependencies=[Depends(integration_authorized)])
def test_afi(request: Request) -> dict:
    """Check AFI health and client scopes without writing."""
    return request.app.state.dependencies.afi.test_access()


__all__ = ["router"]
