"""Tests for capping the images sent to the model in one request."""

from pydantic_ai import BinaryContent, ImageUrl, ModelRequest, ModelResponse, TextPart
from pydantic_ai.messages import UserPromptPart

from chat.agents.history_processors import cap_images


def _image(name: str) -> ImageUrl:
    return ImageUrl(url=f"https://example.com/{name}.png", identifier=name)


def _turn(text: str, *images) -> list:
    """A user request carrying `images`, then the model's answer."""
    return [
        ModelRequest(parts=[UserPromptPart(content=[text, *images])]),
        ModelResponse(parts=[TextPart(content="ok")]),
    ]


def _images_sent(messages) -> list[str]:
    return [
        item.identifier
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, list)
        for item in part.content
        if isinstance(item, (ImageUrl, BinaryContent))
    ]


def test_cap_images_leaves_messages_within_the_limit_untouched():
    """Nothing changes with no limit, or while the request fits in it."""
    messages = _turn("one", _image("a")) + _turn("two", _image("b"))

    assert cap_images(messages, None) == messages
    assert cap_images(messages, 2) == messages


def test_cap_images_replaces_the_oldest_images_with_a_placeholder():
    """The oldest images, inline bytes included, become a line naming them.

    The messages given are left as they were: they are the run's own, which
    get persisted.
    """
    inline = BinaryContent(data=b"png", media_type="image/png", identifier="inline")
    messages = _turn("first", inline) + _turn("second", _image("b")) + _turn("third", _image("c"))

    capped = cap_images(messages, 2)

    assert _images_sent(capped) == ["b", "c"]
    first_content = capped[0].parts[0].content
    assert first_content[0] == "first"
    assert "'inline'" in first_content[1]
    assert "limit of 2 images" in first_content[1]
    assert _images_sent(messages) == ["inline", "b", "c"]


def test_cap_images_keeps_the_current_turn_first():
    """The question being answered keeps its images before older ones.

    Within that turn the first images win, so the pinned project images,
    which follow the user's own attachments, are the ones left out.
    """
    messages = _turn("old", _image("a"), _image("b")) + [
        ModelRequest(
            parts=[UserPromptPart(content=["now", _image("c"), _image("d"), _image("pinned")])]
        )
    ]

    assert _images_sent(cap_images(messages, 4)) == ["b", "c", "d", "pinned"]
    assert _images_sent(cap_images(messages, 2)) == ["c", "d"]
