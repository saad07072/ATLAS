from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import JSONResponse

from backend.app.conversations.errors import (
    ConversationNotFound,
    ConversationStoreUnavailable,
)
from backend.app.conversations.models import (
    ConversationCreate,
    ConversationDeleteResponse,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationMessage,
    ConversationRecord,
    ConversationRename,
)
from backend.app.conversations.runtime import get_conversation_service
from backend.app.conversations.service import (
    MAX_MESSAGE_PAGE_SIZE,
    ConversationService,
)
from backend.app.core.exceptions import ApplicationError
from backend.app.security.identity import require_authenticated_user_id

router = APIRouter(prefix="/conversations")


@router.post("", response_model=ConversationRecord, status_code=status.HTTP_201_CREATED)
def create_conversation(
    request: ConversationCreate,
    user_id: UUID = Depends(require_authenticated_user_id),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationRecord:
    try:
        return service.create(str(user_id), request.title)
    except ConversationStoreUnavailable as exc:
        raise _store_error() from exc


@router.get("", response_model=ConversationListResponse)
def list_conversations(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user_id: UUID = Depends(require_authenticated_user_id),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationListResponse:
    try:
        conversations, has_more = service.list(
            str(user_id),
            limit=limit,
            offset=offset,
        )
        return ConversationListResponse(
            conversations=conversations,
            limit=limit,
            offset=offset,
            has_more=has_more,
        )
    except ConversationStoreUnavailable as exc:
        raise _store_error() from exc


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation(
    conversation_id: UUID,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user_id: UUID = Depends(require_authenticated_user_id),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationDetailResponse:
    try:
        conversation, messages, has_more = service.get(
            str(user_id),
            str(conversation_id),
            message_limit=limit,
            message_offset=offset,
        )
        return ConversationDetailResponse(
            conversation=conversation,
            messages=messages,
            limit=limit,
            offset=offset,
            has_more=has_more,
        )
    except ConversationNotFound as exc:
        raise _not_found() from exc
    except ConversationStoreUnavailable as exc:
        raise _store_error() from exc


@router.get("/{conversation_id}/export")
def export_conversation(
    conversation_id: UUID,
    format: Literal["markdown", "json"] = Query(default="markdown"),
    user_id: UUID = Depends(require_authenticated_user_id),
    service: ConversationService = Depends(get_conversation_service),
) -> Response:
    """Exports an authenticated user's conversation transcript as Markdown or JSON."""
    messages: list[ConversationMessage] = []
    conversation: ConversationRecord | None = None
    offset = 0
    max_pages = 10
    try:
        for _ in range(max_pages):
            page_conv, page_messages, has_more = service.get(
                str(user_id),
                str(conversation_id),
                message_limit=MAX_MESSAGE_PAGE_SIZE,
                message_offset=offset,
            )
            conversation = page_conv
            messages.extend(page_messages)
            if not has_more or not page_messages:
                break
            offset += len(page_messages)
    except ConversationNotFound as exc:
        raise _not_found() from exc
    except ConversationStoreUnavailable as exc:
        raise _store_error() from exc

    if conversation is None:  # pragma: no cover - defensive guard
        raise _not_found()

    exported_at = datetime.now(timezone.utc).isoformat()
    if format == "json":
        payload = {
            "conversation": conversation.model_dump(mode="json"),
            "messages": [msg.model_dump(mode="json") for msg in messages],
            "exported_at": exported_at,
        }
        return JSONResponse(
            content=payload,
            headers={
                "Content-Disposition": f'attachment; filename="atlas-conversation-{conversation.id}.json"'
            },
        )

    lines = [
        f"# {conversation.title}",
        "",
        f"- **Conversation ID:** `{conversation.id}`",
        f"- **Exported At:** `{exported_at}`",
        "",
        "---",
        "",
    ]
    for msg in messages:
        speaker = "User" if msg.role == "user" else "ATLAS"
        lines.append(f"### {speaker} ({msg.created_at.isoformat()})")
        lines.append("")
        lines.append(msg.content)
        lines.append("")

    return Response(
        content="\n".join(lines),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="atlas-conversation-{conversation.id}.md"'
        },
    )


@router.patch("/{conversation_id}", response_model=ConversationRecord)
def rename_conversation(
    conversation_id: UUID,
    request: ConversationRename,
    user_id: UUID = Depends(require_authenticated_user_id),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationRecord:
    try:
        return service.rename(
            str(user_id),
            str(conversation_id),
            request.title,
        )
    except ConversationNotFound as exc:
        raise _not_found() from exc
    except ConversationStoreUnavailable as exc:
        raise _store_error() from exc


@router.delete(
    "/{conversation_id}",
    response_model=ConversationDeleteResponse,
)
def delete_conversation(
    conversation_id: UUID,
    user_id: UUID = Depends(require_authenticated_user_id),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationDeleteResponse:
    try:
        return ConversationDeleteResponse(
            deleted=service.delete(str(user_id), str(conversation_id))
        )
    except ConversationStoreUnavailable as exc:
        raise _store_error() from exc


def _not_found() -> ApplicationError:
    return ApplicationError(
        "Conversation was not found.",
        code="conversation_not_found",
        status_code=404,
    )


def _store_error() -> ApplicationError:
    return ApplicationError(
        "Persistent conversations are unavailable. Please try again later.",
        code="conversation_unavailable",
        status_code=503,
    )
