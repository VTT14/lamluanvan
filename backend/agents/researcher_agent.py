"""Department 2: Scholarly Researcher & Uploaded Source Metadata Enricher."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from typing import Any, List

import httpx
from pydantic import BaseModel, Field

from backend.database import add_log, add_source, get_project, list_sources, update_source
from backend.llm_gateway import LLMGateway


class SearchQueriesSchema(BaseModel):
    queries: List[str] = Field(
        description="Từ 2 đến 4 cụm từ khóa tìm kiếm học thuật ngắn gọn (ưu tiên tiếng Anh học thuật kết hợp 1 truy vấn tiếng Việt nếu đề tài đặc thù Việt Nam)."
    )


class InferredDocMeta(BaseModel):
    title: str = Field(description="Tên chính xác của tài liệu hoặc bài báo.")
    authors: List[str] = Field(description="Danh sách tên tác giả hoặc cơ quan ban hành (nếu rõ).")
    year: str = Field(description="Năm xuất bản/công bố gồm 4 chữ số, hoặc chuỗi rỗng nếu không rõ.")
    venue: str = Field(description="Tên tạp chí, nhà xuất bản, trường đại học hoặc cơ quan phát hành (nếu có).")


def _reconstruct_openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    if not inverted_index:
        return ""
    pos_map: dict[int, str] = {}
    for word, positions in inverted_index.items():
        for p in positions:
            pos_map[p] = word
    if not pos_map:
        return ""
    max_pos = min(max(pos_map.keys()), 600)
    words = [pos_map.get(i, "") for i in range(max_pos + 1)]
    return " ".join(w for w in words if w).strip()


def _search_openalex(query: str, per_page: int = 4) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=6.0, headers={"User-Agent": "ScholarStudio/1.0 (mailto:research@local.app)"}) as client:
            resp = client.get(
                "https://api.openalex.org/works",
                params={"search": query, "per-page": per_page, "select": "id,doi,title,publication_year,authorships,primary_location,abstract_inverted_index"},
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
            for item in data.get("results", []):
                title = (item.get("title") or "").strip()
                abstract = _reconstruct_openalex_abstract(item.get("abstract_inverted_index"))
                if not title or len(abstract) < 60:
                    continue
                authors = []
                for auth in (item.get("authorships") or [])[:6]:
                    name = ((auth.get("author") or {}).get("display_name") or "").strip()
                    if name:
                        authors.append(name)
                loc = item.get("primary_location") or {}
                src_info = loc.get("source") or {}
                venue = (src_info.get("display_name") or "").strip()
                doi_raw = (item.get("doi") or "").strip()
                doi = doi_raw.replace("https://doi.org/", "") if doi_raw else ""
                url = doi_raw or loc.get("landing_page_url") or item.get("id") or ""
                year = str(item.get("publication_year") or "")

                results.append(
                    {
                        "source_type": "academic_paper",
                        "title": title,
                        "authors": authors or ["Unknown Author"],
                        "year": year,
                        "venue": venue or "OpenAlex Indexed Publication",
                        "doi": doi,
                        "url": url,
                        "abstract": abstract,
                        "pages": [{"page": 1, "text": f"Title: {title}\nAuthors: {', '.join(authors)} ({year})\nVenue: {venue}\nAbstract:\n{abstract}"}],
                    }
                )
    except Exception:
        return []
    return results


def _search_arxiv(query: str, max_results: int = 3) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=6.0, follow_redirects=True) as client:
            resp = client.get(
                "https://export.arxiv.org/api/query",
                params={"search_query": f"all:{query}", "start": 0, "max_results": max_results},
            )
            if resp.status_code != 200:
                return []
            root = ET.fromstring(resp.text)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            for entry in root.findall("atom:entry", ns):
                title = " ".join((entry.findtext("atom:title", "", ns) or "").split())
                summary = " ".join((entry.findtext("atom:summary", "", ns) or "").split())
                if not title or len(summary) < 50:
                    continue
                published = (entry.findtext("atom:published", "", ns) or "")[:4]
                url = (entry.findtext("atom:id", "", ns) or "").strip()
                authors = [
                    (a.findtext("atom:name", "", ns) or "").strip()
                    for a in entry.findall("atom:author", ns)
                ]
                authors = [a for a in authors if a][:6]
                results.append(
                    {
                        "source_type": "academic_paper",
                        "title": title,
                        "authors": authors or ["arXiv Preprint"],
                        "year": published,
                        "venue": "arXiv Preprint",
                        "doi": "",
                        "url": url,
                        "abstract": summary,
                        "pages": [{"page": 1, "text": f"Title: {title}\nAuthors: {', '.join(authors)} ({published})\nAbstract:\n{summary}"}],
                    }
                )
    except Exception:
        return []
    return results


def run_research_department(project_id: str, llm: LLMGateway) -> list[dict[str, Any]]:
    project = get_project(project_id)
    if not project:
        raise ValueError("Không tìm thấy dự án.")

    sources = list_sources(project_id, include_pages=True)
    usable_uploaded = [s for s in sources if s.get("include_in_references", True) and s["source_type"] == "uploaded_file"]

    # Chuẩn hóa metadata (tối đa 1 file thiếu metadata mỗi lượt để phản hồi cực nhanh)
    enriched_cnt = 0
    for src in usable_uploaded:
        if enriched_cnt >= 1:
            break
        if (not src.get("authors") or not src.get("year")) and src.get("pages"):
            first_page = src["pages"][0]["text"][:1200]
            enriched_cnt += 1
            try:
                meta = llm.generate_structured(
                    prompt=(
                        f"Tên file: {src['filename']}\n"
                        f"Nội dung trang đầu:\n{first_page}\n\n"
                        "Hãy trích xuất thông tin thư mục (tên tài liệu chuẩn, tác giả/cơ quan ban hành, năm công bố, nơi xuất bản/tạp chí) từ đoạn văn bản trên. Nếu không có năm rõ ràng thì để trống."
                    ),
                    schema_model=InferredDocMeta,
                    system_instruction="Bạn là chuyên viên thư viện học thuật, chỉ trích xuất thông tin có thật trong văn bản, không tự bịa.",
                    tier="fast",
                )
                updates: dict[str, Any] = {}
                if meta.title and len(meta.title.strip()) > 3:
                    updates["title"] = meta.title.strip()
                if meta.authors:
                    updates["authors"] = [a.strip() for a in meta.authors if a.strip()]
                if meta.year:
                    updates["year"] = meta.year.strip()
                if meta.venue:
                    updates["venue"] = meta.venue.strip()
                if updates:
                    update_source(src["id"], **updates)
            except Exception:
                pass

    if usable_uploaded:
        add_log(
            project_id,
            2,
            "Phòng Thu thập Tài liệu",
            f"Đã chuẩn hóa thông tin thư mục cho {len(usable_uploaded)} tài liệu tải lên của bạn.",
        )

    if not project.get("auto_search") and usable_uploaded:
        add_log(
            project_id,
            2,
            "Phòng Thu thập Tài liệu",
            "Chế độ tự tìm kiếm online đang tắt — sử dụng 100% tài liệu do bạn cung cấp.",
            level="success",
        )
        return list_sources(project_id, include_pages=False)

    # Nếu bật tự tìm kiếm hoặc chưa có tài liệu tham khảo nào -> Tìm bài báo khoa học thật trên OpenAlex & arXiv
    add_log(
        project_id,
        2,
        "Phòng Thu thập Tài liệu",
        "Đang lập truy vấn học thuật từ sườn bài để tìm kiếm công trình nghiên cứu trên OpenAlex & arXiv...",
    )
    outline_titles = []
    for ch in project.get("outline") or []:
        outline_titles.append(f"{ch.get('number', '')}: {ch.get('title', '')}")
        for sec in ch.get("sections") or []:
            outline_titles.append(f"  - {sec.get('number', '')} {sec.get('title', '')}")

    is_pro = str((getattr(llm, "settings", None) or {}).get("pro_unlimited_mode", "true")).lower() in ("true", "1", "yes")
    max_queries = 3 if is_pro else 2
    max_papers = 12 if is_pro else 8

    q_res = llm.generate_structured(
        prompt=(
            f"Đề tài: {project['title']}\n"
            f"Mô tả: {project['description']}\n"
            f"Đề cương:\n" + "\n".join(outline_titles[:80]) + "\n\n"
            "Hãy sinh 3 cụm từ khóa tìm kiếm bài báo khoa học sát nhất với các khía cạnh trong đề cương (ưu tiên từ khóa tiếng Anh chuẩn quốc tế để tra cứu OpenAlex/arXiv)."
        ),
        schema_model=SearchQueriesSchema,
        system_instruction="Bạn là chuyên gia tra cứu cơ sở dữ liệu khoa học quốc tế.",
        tier="fast",
    )

    existing_titles = {s["title"].strip().lower() for s in sources if s.get("title")}
    added_count = 0
    active_queries = (q_res.queries or [])[:max_queries]

    def _fetch_for_query(q_str: str) -> tuple[str, list[dict[str, Any]]]:
        cands = _search_openalex(q_str, per_page=5 if is_pro else 4)
        if len(cands) < 2:
            cands.extend(_search_arxiv(q_str, max_results=3 if is_pro else 2))
        return q_str, cands

    if active_queries:
        add_log(
            project_id,
            2,
            "Phòng Thu thập Tài liệu",
            f"Đang tra cứu song song {len(active_queries)} cụm từ khóa trên OpenAlex & arXiv...",
        )
        with ThreadPoolExecutor(max_workers=min(4, len(active_queries))) as pool:
            fetched_batches = list(pool.map(_fetch_for_query, active_queries))

        for _, candidates in fetched_batches:
            for paper in candidates:
                norm_t = paper["title"].strip().lower()
                if norm_t in existing_titles:
                    continue
                existing_titles.add(norm_t)
                saved = add_source(project_id, paper)
                added_count += 1
                add_log(
                    project_id,
                    2,
                    "Phòng Thu thập Tài liệu",
                    f"Đã thu thập [{saved['cite_key']}]: {saved['title'][:85]} ({saved['year'] or 'n.d.'})",
                )
                if added_count >= max_papers:
                    break
            if added_count >= max_papers:
                break

    total_refs = len([s for s in list_sources(project_id, include_pages=False) if s.get("include_in_references")])
    add_log(
        project_id,
        2,
        "Phòng Thu thập Tài liệu",
        f"Hoàn tất kho tài liệu với tổng cộng {total_refs} nguồn tham khảo xác thực.",
        level="success",
    )
    return list_sources(project_id, include_pages=False)
