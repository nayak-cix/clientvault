"""Versioned /api/v1/documents endpoints (Domain D)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.dependencies import (
    get_document_ingestion_service,
    get_document_service,
    get_pagination_params,
    require_any_permission,
    require_permission,
)
from app.schemas.ai import DocumentCategory, DocumentIngestResponse
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams, SortOrder
from app.schemas.documents import (
    DocumentProcessingStatus,
    DocumentRegisterRequest,
    DocumentResponse,
    EvidenceLinkCreateRequest,
    EvidenceLinkResponse,
)
from app.services.auth_service import AuthContext
from app.services.document_ingestion_service import DocumentIngestionService
from app.services.document_service import DocumentService

router = APIRouter(prefix="/documents", tags=["Documents & Evidence"])


@router.post(
    "/upload",
    response_model=ApiEnvelope[DocumentIngestResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Stream, scan, hash, and securely ingest a financial document binary",
)
async def upload_document_binary(
    request: Request,
    client_id: uuid.UUID = Query(...),
    period_id: uuid.UUID | None = Query(default=None),
    document_category: DocumentCategory = Query(default="supporting_evidence"),
    x_filename: str = Header(..., alias="X-Filename", min_length=1, max_length=255),
    content_type: str = Header(default="application/octet-stream", alias="Content-Type"),
    ctx: AuthContext = Depends(require_permission("documents:upload")),
    ingestion: DocumentIngestionService = Depends(get_document_ingestion_service),
) -> ApiEnvelope[DocumentIngestResponse]:
    result = await ingestion.ingest_stream(
        ctx,
        client_id=client_id,
        period_id=period_id,
        document_category=document_category,
        filename=x_filename,
        declared_mime_type=content_type,
        chunks=request.stream(),
    )
    return ApiEnvelope(data=result)


@router.post(
    "",
    response_model=ApiEnvelope[DocumentResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Register validated evidence document metadata",
)
def register_document(
    payload: DocumentRegisterRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("documents:upload")),
    service: DocumentService = Depends(get_document_service),
) -> ApiEnvelope[DocumentResponse]:
    doc, created = service.register_document(ctx, payload, idempotency_key=idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=doc, meta={"idempotent_replay": not created})


@router.get(
    "",
    response_model=PaginatedResponse[DocumentResponse],
    status_code=status.HTTP_200_OK,
    summary="List registered document metadata within the active firm",
)
def list_documents(
    client_id: uuid.UUID | None = Query(default=None),
    period_id: uuid.UUID | None = Query(default=None),
    processing_status: DocumentProcessingStatus | None = Query(default=None),
    sort_by: str = Query(default="created_at", max_length=64),
    sort_order: SortOrder = Query(default="desc"),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(require_permission("documents:read")),
    service: DocumentService = Depends(get_document_service),
) -> PaginatedResponse[DocumentResponse]:
    items, total = service.list_documents(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        client_id=client_id,
        period_id=period_id,
        processing_status=processing_status,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=items,
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@router.get(
    "/{document_id}",
    response_model=ApiEnvelope[DocumentResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve sanitized metadata for a single document",
)
def get_document(
    document_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("documents:read")),
    service: DocumentService = Depends(get_document_service),
) -> ApiEnvelope[DocumentResponse]:
    return ApiEnvelope(data=service.get_document(ctx, document_id=document_id))


@router.post(
    "/evidence-links",
    response_model=ApiEnvelope[EvidenceLinkResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Associate a registered document with a transaction, exception, or match",
)
def attach_evidence(
    payload: EvidenceLinkCreateRequest,
    ctx: AuthContext = Depends(require_permission("documents:upload")),
    service: DocumentService = Depends(get_document_service),
) -> ApiEnvelope[EvidenceLinkResponse]:
    return ApiEnvelope(data=service.attach_evidence(ctx, payload))


@router.delete(
    "/{document_id}",
    response_model=ApiEnvelope[dict[str, str | bool]],
    status_code=status.HTTP_200_OK,
    summary="Soft-delete an unprotected document and synchronize its RAG index removal",
)
def delete_document(
    document_id: uuid.UUID,
    ctx: AuthContext = Depends(require_any_permission("documents:upload", "retention:manage")),
    service: DocumentService = Depends(get_document_service),
) -> ApiEnvelope[dict[str, str | bool]]:
    return ApiEnvelope(data=service.soft_delete_document(ctx, document_id=document_id))
