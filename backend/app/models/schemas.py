from typing import Any, Literal
from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    user_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    language: Literal["auto", "en", "hinglish"] = "auto"
    model: str | None = None  # optional model override
    use_web: bool = True
    deep_think: bool = True
    code_mode: bool = False
    regenerate_of: int | None = None
    reply_to: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Extracted text of a file the user attached with this message.
    # Older clients send it inside metadata instead — both are read.
    document_context: str = ""


class Source(BaseModel):
    title: str
    url: str
    source_type: Literal["knowledge", "web"] = "web"


class ImageResult(BaseModel):
    image_url: str
    thumbnail: str = ""
    title: str = ""
    source_url: str = ""
    source_name: str = ""
    license_safe_source: bool = False
    license_verified: bool = False
    license_note: str = ""
    is_reference: bool = True


class ChatResponse(BaseModel):
    answer: str
    language: Literal["en", "hinglish"]
    confidence: Literal["low", "medium", "high"]
    sources: list[Source]
    images: list[ImageResult] = []
    suggestions: list[str] = []
    thinking: str = ""
    latency_ms: int
    metadata: dict[str, Any] = Field(default_factory=dict)


class FeedbackRequest(BaseModel):
    user_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    message_text: str = Field(min_length=1)
    vote: Literal["up", "down"]
    reason: str | None = None
    category: Literal["irrelevant", "incorrect", "too_slow", "too_long", "other"] | None = None


class NotificationTokenRequest(BaseModel):
    user_id: str = Field(min_length=1)
    token: str = Field(min_length=20)
    platform: Literal["web", "android", "ios"] = "web"


class NotificationTestRequest(BaseModel):
    user_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=400)


class TranscriptFile(BaseModel):
    """A file attached to a transcript message (generated PDF, built
    page…). Saved with the message so the download chip survives a
    reload — previously files only rode the live SSE `done` event."""
    path: str = ""
    size: int = 0
    preview: str = ""
    download_url: str = ""
    preview_url: str = ""
    modified: str = ""


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str
    created_at: str
    thinking: str = ""
    confidence: str = ""
    sources: list[Source] = []
    images: list[ImageResult] = []
    files: list[TranscriptFile] = []
    metadata: dict[str, Any] = Field(default_factory=dict)


class ChatSessionSummary(BaseModel):
    session_id: str
    last_updated: str
    message_count: int
    preview: str = ""


class ChatTranscriptResponse(BaseModel):
    user_id: str
    session_id: str
    messages: list[ChatMessage]
