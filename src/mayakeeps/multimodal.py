"""Translate model-neutral user content without altering provider replay items."""
VISION_ERROR = (
    "The selected model could not process this image request. Select a vision-capable "
    "model in Models and retry; also check its image/context limits and availability. "
    "MayaKeeps did not switch models or drop the images."
)


def has_images(messages):
    return any(
        isinstance(m.get("content"), list)
        and any(b.get("type") in ("image", "image_url", "input_image") for b in m["content"])
        for m in messages
    )


def convert(messages, provider):
    result = []
    for original in messages:
        message = dict(original)
        content = message.get("content")
        if not isinstance(content, list):
            result.append(message)
            continue
        blocks, texts, images = [], [], []
        for block in content:
            if block.get("type") == "image":
                if message.get("role") != "user":
                    raise ValueError("Images are only supported as user content.")
                url = f'data:{block["media_type"]};base64,{block["data"]}'
                if provider == "responses":
                    blocks.append({"type": "input_image", "image_url": url})
                elif provider == "openai":
                    blocks.append({"type": "image_url", "image_url": {"url": url}})
                else:
                    images.append(block["data"])
            elif block.get("type") == "text":
                texts.append(block["text"])
                blocks.append(
                    {"type": "input_text" if provider == "responses" else "text", "text": block["text"]}
                )
            else:
                blocks.append(dict(block))
        if provider == "ollama":
            message["content"] = "\n\n".join(texts)
            if images:
                message["images"] = images
        else:
            message["content"] = blocks
        result.append(message)
    return result
