"""Humanizer Agent implementing blader/humanizer v4.0 rules adapted for Vietnamese & English academic writing."""

from __future__ import annotations

import re
from typing import Any

from backend.llm_gateway import LLMGateway

CITE_TAG_RE = re.compile(r"SRC-\d+")

HUMANIZER_WRITING_RULES = """
KỶ LUẬT VIẾT TỰ NHIÊN (Áp dụng chuẩn blader/humanizer v4.0 — KHÔNG mang giọng máy AI):
1. Đi thẳng vào luận điểm, KHÔNG "rào đón sân khấu" (Staging):
   - Tránh các câu mở đoạn sáo rỗng kiểu "Trong bối cảnh toàn cầu hóa hiện nay...", "Trong kỷ nguyên chuyển đổi số bùng nổ...", "Không thể phủ nhận rằng...".
   - Tránh công thức đối lập giả tạo lặp đi lặp lại kiểu "Không chỉ là X, mà còn là Y", "Đây không đơn thuần là..., mà thực chất là...".
   - Tránh câu kết đoạn giáo điều/tổng kết lại điều vừa nói ("Tóm lại, điều này khẳng định tầm quan trọng to lớn...", "Mở ra một chương mới đầy hứa hẹn...").
2. Không thổi phồng tầm quan trọng (No Inflation):
   - Thay các cụm từ quảng cáo rỗng ("mang tính cách mạng", "then chốt không thể thiếu", "đột phá toàn diện", "bức tranh đa chiều") bằng nhận định chừng mực, chính xác, có số liệu.
3. Nhịp câu đa dạng, tự nhiên (Break AI Rhythm):
   - Xen kẽ câu ngắn và câu phức hợp lý. Không ép mọi ý thành bộ ba tính từ/danh từ song song ("nhanh chóng, hiệu quả và bền vững").
   - Hạn chế tối đa dấu gạch ngang dài (—); ưu tiên dấu phẩy, dấu chấm hoặc tách câu rõ ràng.
4. Định dạng sạch (No Formatting by Rule):
   - Không biến mọi đoạn văn thành danh sách gạch đầu dòng có in đậm đầu dòng (**Tiêu đề:** giải thích...). Ưu tiên văn xuôi phân tích liền mạch, chỉ dùng gạch đầu dòng hoặc bảng khi thực sự cần liệt kê số liệu.
5. Bảo toàn tuyệt đối dữ liệu:
   - Giữ nguyên 100% số liệu, mốc năm, tên riêng, bảng Markdown và mọi mã trích dẫn [SRC-xx].
"""

HUMANIZER_REWRITE_SYSTEM = (
    "Bạn là Biên tập viên Học thuật cấp cao chuyên áp dụng quy chuẩn blader/humanizer v4.0 "
    "để khử hoàn toàn dấu hiệu văn phong AI (staging, không chỉ... mà còn..., câu kết sáo rỗng, "
    "lạm dụng dấu —, bộ ba sáo ngữ, in đậm đầu mọi bullet, thổi phồng tầm quan trọng) "
    "nhưng GIỮ NGUYÊN 100% sự thật, số liệu, bảng Markdown và tất cả mã trích dẫn [SRC-xx]. "
    "Chỉ trả về duy nhất nội dung văn bản đã biên tập hoàn chỉnh, không thêm lời giải thích."
)


def audit_ai_tells(text: str) -> dict[str, Any]:
    """Quickly counts common AI writing tells in a Vietnamese/English passage."""
    raw = text or ""
    em_dashes = raw.count("—")
    not_only_but = len(
        re.findall(
            r"(?:không\s+chỉ\b[^.!?]{3,90}\bmà\s+còn|không\s+đơn\s+thuần\b[^.!?]{3,90}\bmà\s+là|not\s+only\b[^.!?]{3,80}\bbut\s+also)",
            raw,
            flags=re.IGNORECASE,
        )
    )
    staged_openers = len(
        re.findall(
            r"(?:trong\s+bối\s+cảnh\s+(?:toàn\s+cầu\s+hóa|chuyển\s+đổi\s+số|hiện\s+nay)|trong\s+kỷ\s+nguyên|không\s+thể\s+phủ\s+nhận\s+rằng)",
            raw,
            flags=re.IGNORECASE,
        )
    )
    bold_lead_bullets = len(re.findall(r"(?m)^\s*[-*•]\s+\*\*[^*]{2,60}:\*\*", raw))
    inflated_words = len(
        re.findall(
            r"\b(?:then\s+chốt\s+không\s+thể\s+thiếu|mang\s+tính\s+cách\s+mạng|kỷ\s+nguyên\s+mới|bức\s+tranh\s+đa\s+chiều|đột\s+phá\s+toàn\s+diện)\b",
            raw,
            flags=re.IGNORECASE,
        )
    )
    total = em_dashes + not_only_but + staged_openers + bold_lead_bullets + inflated_words
    return {
        "total_tells": total,
        "em_dashes": em_dashes,
        "not_only_but": not_only_but,
        "staged_openers": staged_openers,
        "bold_lead_bullets": bold_lead_bullets,
        "inflated_words": inflated_words,
    }


def humanize_section_text(
    content_md: str,
    section_title: str,
    project_title: str,
    llm: LLMGateway,
) -> tuple[str, dict[str, Any]]:
    """
    Rewrites a drafted section using blader/humanizer v4.0 rules while strictly preserving
    every [SRC-xx] citation tag and factual figure.
    """
    original = (content_md or "").strip()
    if not original or len(original) < 60:
        return original, {"before": audit_ai_tells(original), "after": audit_ai_tells(original), "preserved_citations": True}

    before_stats = audit_ai_tells(original)
    orig_cites = set(CITE_TAG_RE.findall(original))

    prompt = f"""
ĐỀ TÀI: "{project_title}"
MỤC ĐANG BIÊN TẬP: "{section_title}"

{HUMANIZER_WRITING_RULES}

VĂN BẢN GỐC CẦN KHỬ VĂN PHONG AI (GIỮ NGUYÊN MỌI SỐ LIỆU, BẢNG MARKDOWN VÀ MÃ [SRC-xx]):
---
{original}
---

NHIỆM VỤ:
1. Rà soát và viết lại tự nhiên như một nhà nghiên cứu/tác giả thật viết, loại bỏ các mẫu câu máy móc (mở đoạn rào đón, "không chỉ... mà còn...", câu kết rập khuôn, lạm dụng dấu —, từ ngữ thổi phồng, in đậm đầu mọi gạch đầu dòng).
2. TUYỆT ĐỐI giữ lại đầy đủ mọi mã trích dẫn {sorted(orig_cites) if orig_cites else '(nếu có)'} ở đúng câu chứa thông tin tương ứng và giữ nguyên các bảng Markdown (`| ... |`).
3. KHÔNG thêm dòng tiêu đề mục ở đầu và KHÔNG viết lời bình luận trước/sau văn bản.
"""
    rewritten = llm.generate_text(
        prompt=prompt,
        system_instruction=HUMANIZER_REWRITE_SYSTEM,
        tier="deep",
        temperature=0.35,
    ).strip()

    # Bảo vệ chống rơi mã trích dẫn [SRC-xx] hoặc cắt cụt văn bản bất thường
    new_cites = set(CITE_TAG_RE.findall(rewritten))
    missing_cites = orig_cites - new_cites
    too_short = len(rewritten) < int(len(original) * 0.55)

    if not rewritten or too_short or (orig_cites and len(missing_cites) > 0):
        # Nếu lượt rewrite vô tình làm rơi trích dẫn, chạy thêm 1 lượt nhắc giữ nguyên trích dẫn hoặc trả về bản gốc an toàn
        if rewritten and missing_cites and not too_short:
            # Gắn nhắc bổ sung an toàn hoặc giữ nguyên bản gốc nếu rơi quá nhiều
            return original, {
                "before": before_stats,
                "after": before_stats,
                "preserved_citations": True,
                "fallback_used": True,
            }
        return original, {
            "before": before_stats,
            "after": before_stats,
            "preserved_citations": True,
            "fallback_used": True,
        }

    after_stats = audit_ai_tells(rewritten)
    return rewritten, {
        "before": before_stats,
        "after": after_stats,
        "preserved_citations": True,
        "fallback_used": False,
    }
