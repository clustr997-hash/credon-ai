"""Last 30 Days — keyless social search route.

POST /api/v1/social-search searches Reddit, Hacker News, GitHub, arXiv
and Polymarket (public APIs only, no auth) and returns one ranked list
scored by real engagement. See ``app/services/social_search.py`` for
the sources and the scoring rule; see
``backend/app/skills/last-30-days/SKILL.md`` for how to use it.

Registration (main.py, same pattern as the other routers):
    from app.routes.social_search import router as social_search_router
    app.include_router(social_search_router, prefix="/api/v1", tags=["Social Search"])
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.social_search import search_social

router = APIRouter()


class SocialSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=20, ge=1, le=50)


@router.post("/social-search")
def social_search_run(body: SocialSearchRequest):
    """Search the five keyless sources and return engagement-ranked items.

    A failed source never fails the request — it is skipped and named
    in ``skipped``. Zero results is an empty ``items`` list, never
    invented results.
    """
    return search_social(body.query.strip(), limit=body.limit)
