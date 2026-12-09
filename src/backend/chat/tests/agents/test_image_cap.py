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


def test_cap_images_keeps_history_within_the_limit_untouched():
    """Nothing changes while the request holds no more images than allowed."""
    messages = _turn("one", _image("a")) + _turn("two", _image("b"))

    assert cap_images(messages, 2) == messages


def test_cap_images_without_a_limit_sends_every_image():
    """A model with no known limit keeps getting every image."""
    messages = [message for name in "abcdefghij" for message in _turn(name, _image(name))]

    assert _images_sent(cap_images(messages, None)) == list("abcdefghij")


def test_cap_images_drops_the_oldest_images_first():
    """Only the most recent images reach the model."""
    messages = [message for name in "abcdefghi" for message in _turn(name, _image(name))]

    assert _images_sent(cap_images(messages, 8)) == list("bcdefghi")


def test_cap_images_leaves_a_placeholder_for_a_dropped_image():
    """The model is told an image was there, and which one."""
    messages = _turn("first", _image("a")) + _turn("second", _image("b"))

    capped = cap_images(messages, 1)

    first_content = capped[0].parts[0].content
    assert first_content[0] == "first"
    assert isinstance(first_content[1], str)
    assert "a" in first_content[1]
    assert "1 most recent" in first_content[1]


def test_cap_images_does_not_change_the_messages_it_is_given():
    """The run's own messages, which get persisted, keep their images."""
    messages = _turn("first", _image("a")) + _turn("second", _image("b"))

    cap_images(messages, 1)

    assert _images_sent(messages) == ["a", "b"]


def test_cap_images_counts_binary_images():
    """Inline image bytes count toward the limit like URLs do."""
    inline = BinaryContent(data=b"png", media_type="image/png", identifier="inline")
    messages = _turn("first", inline) + _turn("second", _image("b"))

    assert _images_sent(cap_images(messages, 1)) == ["b"]


def test_cap_images_keeps_the_first_images_of_an_oversized_current_turn():
    """A turn over the limit on its own keeps its first images.

    Pinned project images come after the user's own attachments, so they are
    the ones left out.
    """
    messages = _turn("old", _image("old")) + [
        ModelRequest(
            parts=[UserPromptPart(content=["now", _image("x"), _image("y"), _image("pinned")])]
        )
    ]

    assert _images_sent(cap_images(messages, 2)) == ["x", "y"]


def test_cap_images_gives_the_current_turn_priority_over_history():
    """The images of the question being answered are kept before older ones."""
    messages = _turn("old", _image("a"), _image("b")) + [
        ModelRequest(parts=[UserPromptPart(content=["now", _image("c"), _image("d")])])
    ]

    assert _images_sent(cap_images(messages, 3)) == ["b", "c", "d"]
