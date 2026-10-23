"""Tiny message value objects for the unchanged upstream presentation helpers."""
from __future__ import annotations


class MessageSegment:
    def __init__(self, type: str, data: dict):
        self.type, self.data = type, data

    @classmethod
    def text(cls, text: str):
        return cls("text", {"text": text})

    @classmethod
    def image(cls, file: str):
        return cls("image", {"file": file})

    @classmethod
    def at(cls, user_id: str):
        return cls("at", {"qq": str(user_id)})


class Message(list):
    def __init__(self, parts=()):
        if isinstance(parts, str):
            parts = [MessageSegment.text(parts)]
        elif isinstance(parts, MessageSegment):
            parts = [parts]
        super().__init__(parts)


def sdk_segments(message) -> list[dict]:
    if isinstance(message, str):
        message = Message(message)
    result = []
    for part in message:
        if part.type == "text":
            result.append({"type": "text", "data": str(part.data["text"])})
        elif part.type == "image":
            file = part.data["file"]
            if not file.startswith("base64://"):
                raise ValueError("Resolve original media to a validated local image before sending")
            # SDK media content becomes Host binary_data; data is only its caption.
            result.append({"type": "image", "content": file.removeprefix("base64://")})
        elif part.type == "at":
            result.append({"type": "at", "data": {"target_user_id": str(part.data["qq"])}})
        elif part.type == "reply":
            result.append({"type": "reply", "data": {"target_message_id": str(part.data["id"])}})
        else:
            raise ValueError("Unsupported original message segment: " + part.type)
    return result
