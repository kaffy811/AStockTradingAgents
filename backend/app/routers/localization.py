from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, model_validator

from app.dependencies import get_current_user
from app.services.english_localization_service import english_capabilities, localize_english

router = APIRouter(prefix="/localization", tags=["localization"])


class EnglishTranslationRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=32)
    retry: bool = False

    @model_validator(mode="after")
    def limit_size(self):
        if sum(len(text.encode("utf-8")) for text in self.texts) > 12000:
            raise ValueError("translation batch is too large")
        return self


@router.get("/capabilities")
async def get_localization_capabilities(response: Response) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    return english_capabilities()


@router.post("/english", dependencies=[Depends(get_current_user)])
async def translate_english(body: EnglishTranslationRequest, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    results = localize_english(body.texts)
    # Keep ordering and duplicate entries; null never means source data is missing.
    return {"results": results, "translations": [item.get("text") for item in results]}
