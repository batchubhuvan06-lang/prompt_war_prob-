"""Route for standalone AI image analysis to pre-fill report forms."""

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from app.models import ImageAnalysisResponse
from app.services.gemini import ImageAnalysisUnavailableError
from app.services.images import validate_and_sanitize_image
from app.services.rate_limit import rate_limit_dependency

router = APIRouter(prefix="/api", tags=["analyze"])


@router.post(
    "/analyze-image",
    response_model=ImageAnalysisResponse,
    dependencies=[Depends(rate_limit_dependency("analyze_image"))],
)
async def analyze_image(
    request: Request,
    image: UploadFile = File(...),
) -> ImageAnalysisResponse:
    """Validate an uploaded photo and extract attributes + quality/appropriateness."""
    sanitized_bytes, mime_type, _ = await validate_and_sanitize_image(image)
    gemini = request.app.state.gemini
    try:
        result = gemini.analyze_image(sanitized_bytes, mime_type)
    except ImageAnalysisUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail="Image analysis service is temporarily unavailable; please fill the form manually.",
        ) from exc

    if not result.is_appropriate:
        raise HTTPException(
            status_code=422,
            detail="This image was flagged as inappropriate and cannot be uploaded.",
        )
    return result
