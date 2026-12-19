"""Entries above the organization's limit wait for the approval of another person."""

from typing import Any, Dict

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from packages.agents.approval_service import propose_state_changing_action
from packages.auth.dependencies import UserTokenPayload
from packages.database.tenant_context import TenantDB
from packages.schemas.erp import ApprovalPending


async def request_second_person(
    db: TenantDB, user: UserTokenPayload, tool_name: str, inputs: Dict[str, Any]
) -> JSONResponse:
    action = await propose_state_changing_action(
        db,
        user.org_id,
        tool_name,
        {key: value for key, value in inputs.items() if value is not None},
        requested_by_id=user.user_id,
        requester_email=user.email,
        description=f"{tool_name.replace('_', ' ').capitalize()}, entered by {user.email}",
        entered_by_person=True,
    )
    pending = ApprovalPending(
        action_id=action.id, detail="The amount is above your organization's limit. Another manager must approve it."
    )
    return JSONResponse(status_code=202, content=jsonable_encoder(pending))
