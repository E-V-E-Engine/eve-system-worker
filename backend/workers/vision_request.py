"""Only send attachments to a vision model explicitly configured by the operator."""
import os


def describe_images(client, prompt, files):
    images = [item for item in files or [] if item.get("mime_type", "").startswith("image/")]
    if not images:
        return None
    model = os.getenv("GROQ_VISION_MODEL", "").strip()
    if not model:
        raise ValueError("Image input requires GROQ_VISION_MODEL on this worker.")
    parts = [{"type": "text", "text": prompt}]
    for item in images:
        mime = item["mime_type"]
        if mime not in {"image/jpeg", "image/png", "image/webp"} or not item.get("content"):
            raise ValueError("Attach a PNG, JPEG or WebP image.")
        url = f"data:{mime};base64,{item['content']}"
        parts.append({"type": "image_url", "image_url": {"url": url}})
    try:
        response = client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": parts}], max_tokens=4096
        )
        result = response.choices[0].message.content
        if not result or not result.strip():
            raise ValueError("Empty vision response")
        return result
    except Exception:
        raise RuntimeError("Image analysis failed. Check your configured vision model.") from None
