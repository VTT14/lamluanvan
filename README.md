# ScholarStudio AI — Công ty AI Viết Báo cáo & Luận văn (Web App 1 Người dùng)

Ứng dụng Web chạy trực tiếp trên máy cá nhân mô phỏng một công ty nghiên cứu & biên tập gồm **5 phòng ban AI chuyên biệt**:

1. **Phòng 1 — Quản lý Dự án & Đề cương (`backend/agents/pm_agent.py`):**
   - Tự động quét tài liệu tải lên để nhận diện **Bài báo cáo/luận văn mẫu**.
   - Hỏi người dùng có muốn lập sườn bài theo cấu trúc (và định dạng trang) của bài mẫu không.
   - Cung cấp trình chỉnh sửa sườn bài trực quan trên Web (thêm/xóa/sửa/đổi thứ tự chương mục hoặc nhờ AI tinh chỉnh) trước khi người dùng bấm **Xác nhận (Confirm)**.
2. **Phòng 2 — Thu thập Tài liệu (`backend/agents/researcher_agent.py`):**
   - Chuẩn hóa thông tin thư mục (tác giả, năm, nơi xuất bản) từ file PDF/DOCX người dùng cung cấp.
   - Tự động tra cứu thêm các bài báo khoa học xác thực từ **OpenAlex** và **arXiv** theo sườn bài đã duyệt.
3. **Phòng 3 — Đọc hiểu & Phân tích (`backend/agents/analyst_agent.py`):**
   - Đọc sâu từng trang tài liệu, bóc tách thành các **Thẻ bằng chứng (Evidence Cards)** có gắn mã nguồn `[SRC-xx]`, số trang và số liệu thống kê cho từng mục.
4. **Phòng 4 — Biên tập Nội dung (`backend/agents/writer_agent.py`):**
   - Viết chuyên sâu từng mục nhỏ dựa trên thẻ bằng chứng, nối mạch chuyển ý mượt mà giữa các phần và tuân thủ kỷ luật không bịa trích dẫn.
5. **Phòng 5 — Kiểm duyệt & Chế bản (`backend/agents/qa_formatter.py`):**
   - Đối chiếu toàn bộ trích dẫn với kho nguồn gốc, tự động chặn mã trích dẫn ảo.
   - Biên dịch trích dẫn và Danh mục Tài liệu tham khảo theo 3 chuẩn: **Chuẩn Bộ GD&ĐT Việt Nam**, **APA 7th**, **IEEE**.
   - Xuất file **Word (`.docx`)** và **PDF (`.pdf`)** hoàn chỉnh (trang bìa, mục lục, căn đều Justify 13pt Times New Roman, bảng biểu kẻ khung, đánh số trang).

---

## Cách khởi chạy nhanh trên Windows

- **Cách 1 (Nhấp đúp 1 chạm):** Nhấp đúp vào file `start.bat` trong thư mục dự án. Ứng dụng sẽ tự động khởi chạy máy chủ và mở trình duyệt tại `http://127.0.0.1:8765`.
- **Cách 2 (Dòng lệnh):**
  ```powershell
  cd C:\Users\ACER\.gemini\antigravity\scratch\ai-report-company
  uv run python main.py
  ```

## Thiết lập API Key lần đầu
1. Khi giao diện Web mở lên, bấm nút **⚙️ Cài đặt Nguồn AI** ở góc dưới bên trái.
2. Chọn **Google Gemini API** (nhập khóa lấy từ Google AI Studio), hoặc **OpenAI**, hoặc **Ollama Local** (chạy offline miễn phí trên máy).
3. Bấm **🔌 Kiểm tra kết nối** → **💾 Lưu cài đặt** và bắt đầu tạo dự án báo cáo đầu tiên!
