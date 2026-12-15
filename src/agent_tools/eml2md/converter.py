"""Zero-dependency pure-Python EML (RFC 5322 / MIME) email to Markdown converter.

Extracts structured email headers (Subject, From, To, Cc, Date), converts rich HTML
or plain-text bodies, resolves inline cid: images via ImageCollector (with VLM
captioning support), and catalogs email attachments.
"""

from __future__ import annotations

import email
import email.policy
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from ..common import ConvertOptions, ConvertResult, clean_markdown, read_input_bytes
from ..html2md import html_fragment_to_markdown
from ..images import ImageCollector


def _format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _decode_part_text(part: EmailMessage) -> str:
    try:
        content = part.get_content()
        if isinstance(content, str):
            return content
    except Exception:
        pass
    payload = part.get_payload(decode=True)
    if not isinstance(payload, (bytes, bytearray)):
        return ""
    charset = part.get_content_charset() or "utf-8"
    for enc in (charset, "utf-8", "gb18030", "latin-1"):
        try:
            return bytes(payload).decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return bytes(payload).decode("utf-8", errors="replace")


def eml_to_markdown(
    source: str | Path | bytes,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert an RFC 5322 / MIME .eml email file or bytes into structured Markdown."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)
    msg = email.message_from_bytes(raw, policy=email.policy.default)

    subject = str(msg.get("Subject", "") or "").strip()
    sender = str(msg.get("From", "") or "").strip()
    to_addr = str(msg.get("To", "") or "").strip()
    cc_addr = str(msg.get("Cc", "") or "").strip()
    date_str = str(msg.get("Date", "") or "").strip()
    message_id = str(msg.get("Message-ID", "") or "").strip()

    metadata: dict[str, Any] = {
        k: v
        for k, v in {
            "subject": subject,
            "from": sender,
            "to": to_addr,
            "cc": cc_addr,
            "date": date_str,
            "message_id": message_id,
        }.items()
        if v
    }

    collector = ImageCollector(opts, prefix="eml_img")
    plain_parts: list[str] = []
    html_parts: list[str] = []
    cid_images: dict[str, tuple[bytes, str, str]] = {}  # cid -> (bytes, mime, filename)
    inline_images_no_cid: list[tuple[bytes, str, str]] = []
    attachments: list[dict[str, Any]] = []
    warnings: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            ctype = (part.get_content_type() or "application/octet-stream").lower()
            disp = (part.get_content_disposition() or "").lower()
            filename = part.get_filename() or ""
            cid_raw = (part.get("Content-ID") or "").strip().strip("<>")

            if ctype == "text/plain" and disp != "attachment":
                text = _decode_part_text(part).strip()
                if text:
                    plain_parts.append(text)
            elif ctype == "text/html" and disp != "attachment":
                html_str = _decode_part_text(part).strip()
                if html_str:
                    html_parts.append(html_str)
            elif ctype.startswith("image/"):
                payload = part.get_payload(decode=True)
                if isinstance(payload, (bytes, bytearray)) and payload:
                    img_bytes = bytes(payload)
                    if cid_raw:
                        cid_images[cid_raw] = (img_bytes, ctype, filename or f"{cid_raw}")
                    elif disp == "attachment":
                        attachments.append(
                            {
                                "filename": filename or "image",
                                "content_type": ctype,
                                "size": len(img_bytes),
                                "image_bytes": img_bytes,
                            }
                        )
                    else:
                        inline_images_no_cid.append((img_bytes, ctype, filename))
            else:
                payload = part.get_payload(decode=True)
                size = len(payload) if isinstance(payload, (bytes, bytearray)) else 0
                if filename or disp == "attachment":
                    att_item: dict[str, Any] = {
                        "filename": filename or "(unnamed attachment)",
                        "content_type": ctype,
                        "size": size,
                    }
                    if ctype in ("text/plain", "text/csv", "text/markdown") and 0 < size <= 65536:
                        txt_att = _decode_part_text(part).strip()
                        if txt_att:
                            att_item["text_content"] = txt_att
                    attachments.append(att_item)
    else:
        ctype = (msg.get_content_type() or "text/plain").lower()
        text = _decode_part_text(msg).strip()
        if ctype == "text/html":
            if text:
                html_parts.append(text)
        elif text:
            plain_parts.append(text)

    used_cids: set[str] = set()

    def _resolve_cid(src: str, alt: str) -> str | None:
        if src.lower().startswith("cid:"):
            cid_key = src[4:].strip().strip("<>")
            entry = cid_images.get(cid_key)
            if entry is not None:
                used_cids.add(cid_key)
                img_bytes, mime, fname = entry
                return collector.add_image(
                    img_bytes,
                    mime=mime,
                    alt=alt or Path(fname).stem,
                    preferred_name=Path(fname).name if "." in fname else None,
                )
        return None

    body_md = ""
    if html_parts:
        converted_chunks: list[str] = []
        for hp in html_parts:
            chunk_md, _ = html_fragment_to_markdown(
                hp,
                options=opts,
                collector=collector,
                image_resolver=_resolve_cid,
            )
            if chunk_md.strip():
                converted_chunks.append(chunk_md.strip())
        body_md = "\n\n".join(converted_chunks)

    plain_md = "\n\n".join(plain_parts).strip()
    if not body_md.strip() and plain_md:
        body_md = plain_md

    # Build final structured Markdown
    sections: list[str] = []
    if subject:
        sections.append(f"# {subject}")

    header_lines: list[str] = []
    if sender:
        header_lines.append(f"- **From:** {sender}")
    if to_addr:
        header_lines.append(f"- **To:** {to_addr}")
    if cc_addr:
        header_lines.append(f"- **Cc:** {cc_addr}")
    if date_str:
        header_lines.append(f"- **Date:** {date_str}")
    if header_lines:
        sections.append("\n".join(header_lines))

    if body_md.strip():
        sections.append(body_md.strip())

    # Emit any unreferenced inline images
    extra_imgs: list[str] = []
    for cid_key, (img_bytes, mime, fname) in cid_images.items():
        if cid_key not in used_cids:
            md_img = collector.add_image(
                img_bytes,
                mime=mime,
                alt=Path(fname).stem,
                preferred_name=Path(fname).name if "." in fname else None,
            )
            if md_img:
                extra_imgs.append(md_img)
    for img_bytes, mime, fname in inline_images_no_cid:
        md_img = collector.add_image(
            img_bytes,
            mime=mime,
            alt=Path(fname).stem if fname else "",
            preferred_name=Path(fname).name if fname and "." in fname else None,
        )
        if md_img:
            extra_imgs.append(md_img)
    if extra_imgs:
        sections.append("\n\n".join(extra_imgs))

    if attachments:
        att_lines = ["## Attachments", ""]
        metadata["attachments"] = [
            {"filename": a["filename"], "content_type": a["content_type"], "size": a["size"]}
            for a in attachments
        ]
        for att in attachments:
            line = f"- **{att['filename']}** (`{att['content_type']}`, {_format_size(att['size'])})"
            att_lines.append(line)
            if "image_bytes" in att:
                md_img = collector.add_image(
                    att["image_bytes"],
                    mime=att["content_type"],
                    alt=Path(att["filename"]).stem,
                    preferred_name=Path(att["filename"]).name,
                )
                if md_img:
                    att_lines.append(f"  {md_img}")
            elif "text_content" in att:
                att_lines.append("")
                att_lines.append(f"```\n{att['text_content']}\n```")
        sections.append("\n".join(att_lines))

    return ConvertResult(
        markdown=clean_markdown("\n\n".join(sections)),
        source_format="eml",
        source_path=src_path,
        page_count=1,
        metadata=metadata,
        warnings=warnings,
        extracted_images=collector.saved_paths,
        images=collector.image_assets,
    )
