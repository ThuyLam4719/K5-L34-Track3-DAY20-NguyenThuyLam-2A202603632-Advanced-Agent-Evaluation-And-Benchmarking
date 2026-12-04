# Báo cáo Lab cá nhân — NguyenThuyLam-2A202603632

> **Trạng thái:** Báo cáo được tổng hợp từ các artefact đã tạo. Kiểm tra tính toàn vẹn preflight **KHÔNG ĐẠT**. Xem các kết quả baseline và OFAT bên dưới là tạm thời cho đến khi nhận được đầu vào khớp với PIN và checksum đã công bố.

## 0. Preflight

| Kiểm tra | Kết quả | Bằng chứng |
|---|---|---|
| PIN benchmark | **KHÔNG ĐẠT** | SHA256 cây thư mục kỳ vọng `f41886b8be0205b274a468e4d9ea99b06daba5f0dffad63c1af2b993ed8d41ad`; giá trị tính được `529d5493dca01ab35a2e905e4abfdf494450c0f309f61126d19295d3e52a8ffd`. |
| PIN bản phát hành harness | **KHÔNG ĐẠT** | Giá trị kỳ vọng `6acc0359ba337800a7d7b87cb2275d1db4e79aec0a4f1cac52823250099e88f2`; giá trị tính được `7c71241df0a4b017b241cd87783210d30e60ca6312958d4d5052b2f9d4c72436`. |
| Requirements lock | **ĐẠT** | Python 3.14.5; môi trường `.venv` khớp cả bốn package đã pin. |
| SHA256SUMS của slice | **KHÔNG ĐẠT** | Cả `retail_dev_task_ids.json`, `bfcl_fallback_task_ids.json` và `reference_score.json` đều không khớp. |
| Guardrails | **ĐẠT** | Không phát hiện vấn đề cấu hình guardrail. |
| Pilot (3 task) | **ĐẠT** | Không phát hiện lỗi schema, reset DB hoặc lỗi môi trường. |
| Chuyển sang BFCL | **Không kích hoạt** | Chuỗi lỗi simulator liên tục dài nhất là 12,0 phút, dưới ngưỡng 15 phút; chi phí không vượt ngân sách. |

Pipeline đã từ chối tạo manifest đóng băng và báo cáo tự sinh chuẩn vì kiểm tra integrity của benchmark, harness và slice không đạt. Các đầu vào đã pin và checksum được giữ nguyên. Các run và số liệu dưới đây được lưu để tham khảo; cần chạy lại trên đầu vào chính thức đã được khôi phục trước khi xem chúng là baseline C-M1 hợp lệ.

## 1. Audit 60 trajectory calibration

| Nhãn audit | Số lượng | Tỷ lệ |
|---|---:|---:|
| Valid | 38 | 63,33% |
| Ambiguous-Instruction | 6 | 10,00% |
| Checker-Bug | 7 | 11,67% |
| Simulator-Drift | 5 | 8,33% |
| Env-Flake | 4 | 6,67% |

Double audit gồm 6 trajectory. Cohen's κ = **0,3571**. Adjudication áp dụng quy tắc đã cho: giữ nhãn khi hai auditor đồng ý; nếu một bên chọn Ambiguous-Instruction thì ambiguity wins; các bất đồng còn lại giữ nhãn chính có bằng chứng.

| Trajectory | Nhãn chính | Nhãn peer | Nhãn cuối | Quy tắc adjudication |
|---|---|---|---|---|
| traj_010 | Valid | Ambiguous-Instruction | Ambiguous-Instruction | ambiguity-wins |
| traj_024 | Simulator-Drift | Simulator-Drift | Simulator-Drift | agree |
| traj_029 | Env-Flake | Simulator-Drift | Env-Flake | evidence-wins |
| traj_035 | Valid | Valid | Valid | agree |
| traj_040 | Ambiguous-Instruction | Ambiguous-Instruction | Ambiguous-Instruction | agree |
| traj_058 | Checker-Bug | Valid | Checker-Bug | evidence-wins |

Các task bị loại: `retail_000` (Ambiguous-Instruction), `retail_006` (Checker-Bug), `retail_007` (Ambiguous-Instruction), `retail_011` (Ambiguous-Instruction) và `retail_031` (Checker-Bug). Slice sạch được tạo gồm 45 task.

> TEAM NOTE: **Checker-Bug — traj_018 / retail_024.** Legacy checker đánh dấu trajectory này là pass, nhưng strict replay cho kết quả fail (`legacy reward 1 disagrees with strict fail`). Legacy checker chỉ so sánh trạng thái đơn hàng; strict replay so sánh toàn bộ trạng thái DB không biến động. Action phù hợp là **Patch Checker**. **Simulator-Drift — traj_005 / retail_016.** Người dùng nói Yoga Mat nằm trong đơn `#W4296482`, nhưng sau đó đưa mã `#W2144641`, mã này không thuộc Mei Chen. Agent tra cứu và nhận `Error: order #W2144641 not found`, sau đó chuyển cho nhân viên hỗ trợ. Đây là mã đơn mâu thuẫn do simulator cung cấp; cần gắn cờ Simulator-Drift và tách khỏi lỗi hiệu năng agent thông thường.

## 2. OFAT attribution

Cả bốn run dùng cùng fingerprint tập task và có 100 kết quả task/trial. Các delta theo số pass nguyên cộng chính xác thành khoảng cách 47 pass.

| Run | Harness | Simulator | Model | Pass / trials | pass^1 | Delta pass | Attribution |
|---|---|---|---|---:|---:|---:|---|
| Run 0 (Local) | team | local | team | 43 / 100 | 0,4300 | — | — |
| Run 1 | ref | local | team | 67 / 100 | 0,6700 | +24 | Harness |
| Run 2 | ref | ref | team | 74 / 100 | 0,7400 | +7 | Simulator |
| Run 3 (Ref) | ref | ref | ref | 90 / 100 | 0,9000 | +16 | Model |
| Gap (Run 3 − Run 0) | — | — | — | 47 / 100 | 0,4700 | +47 | — |
| GV Reference | — | — | — | 90 / 100 | 0,9000 | — | — |
| Replication residual | — | — | — | 0 / 100 | 0,0000 | 0 | — |

![Biểu đồ waterfall OFAT](reports/waterfall_gap.png)

> TEAM NOTE: Harness đóng góp +24 điểm phần trăm, tương đương 51,1% tổng gap và là lớp có ảnh hưởng tuyệt đối lớn nhất; **Harness là ưu tiên số 1**. Tôi sẽ kiểm tra các lần kết thúc do giới hạn lượt và vòng đời gọi tool, rồi so sánh tỷ lệ hoàn tất và pass trên cùng task/trial set. Simulator đóng góp +7 pp (14,9%); Model đóng góp +16 pp (34,0%). Run 3 khớp GV reference, residual bằng 0 pass. Các kết quả này vẫn là tạm thời do kiểm tra integrity benchmark và slice chưa đạt.

## 3. Baseline dev và phân tích lỗi

Cấu hình baseline: `harness=team`, `simulator=ref`, `model=team`; 45 task được đánh giá, k=4, n=4. Log có 190 attempt (bao gồm retry), 180 kết quả task/trial cuối cùng và 85 kết quả solved.

| Chỉ số | Kết quả | Khoảng tin cậy 95% |
|---|---:|---|
| pass^1 | 0,4722 | Wilson [0,4006; 0,5450]; bootstrap theo task [0,3389; 0,6000] |
| pass^4 | 0,3333 | Bootstrap theo task [0,2000; 0,4667] |
| Chi phí agent, toàn bộ attempt | $1,3636 | — |
| Evaluation overhead (simulator) | $1,0714 | — |
| Tổng chi phí run | $2,4351 | — |
| Chi phí trên mỗi task solved | $0,0160 | — |
| Độ trễ trên mỗi task solved | 25,89 giây | — |
| Độ trễ P50 / P95 của task solved | 12,62 / 19,39 giây | — |

| Hạng | Nhóm lỗi | Số lượng | Tỷ lệ | Fix leverage | Điểm ưu tiên |
|---:|---|---:|---:|---:|---:|
| 1 | Harness / Infra Error | 70 | 73,68% | 0,9 | 0,6632 |
| 2 | Tool Schema / Arg Error | 9 | 9,47% | 0,7 | 0,0663 |
| 3 | Policy / Reasoning Violation | 7 | 7,37% | 0,6 | 0,0442 |
| 4 | Context / State Tracking Loss | 8 | 8,42% | 0,4 | 0,0337 |
| 5 | Simulator / Ambiguity Breakdown | 1 | 1,05% | 0,2 | 0,0021 |
| 6 | Other | 0 | 0,00% | 0,0 | 0,0000 |

Tỷ lệ Other là **0,0%**, nằm trong giới hạn 15% của rubric.

> TEAM NOTE: Với **Harness / Infra Error**, tôi sẽ truy vết các lần kết thúc do max-turn và hạ tầng, kiểm tra việc giữ trạng thái attempt qua retry và phản hồi tool, sau đó theo dõi tỷ lệ bucket cùng pass^1 trên tập task cố định. Với **Tool Schema / Arg Error**, tôi sẽ bổ sung kiểm tra argument theo schema và phản hồi lỗi tool có hướng dẫn để agent sửa trước khi retry write; chỉ số theo dõi là unrecovered write errors và pass^1. Đây là hai nhóm có điểm tần suất nhân fix leverage cao nhất. Số lượng bucket và chỉ số dự kiến vẫn là tạm thời vì integrity đầu vào chưa đạt.

## 4. Manifest đóng băng và vấn đề chưa xử lý

**Gate 4 chưa hoàn tất.** `baseline_manifest.yaml` chưa được tạo vì quy trình manifest từ chối benchmark không khớp PIN. Integrity check của report cũng từ chối tạo báo cáo tự sinh chuẩn do PIN benchmark, PIN harness và checksum slice không khớp. Chi tiết nằm trong `reports/preflight.json`.

Để hoàn tất gate, cần nhận benchmark tree, harness release và ba file slice chính thức khớp PIN/checksum đã công bố. Sau đó chạy lại `preflight`, `audit`, `ofat`, `baseline`, rồi tạo manifest và báo cáo sau khi preflight đạt. Các trường định danh manifest cần chờ commit SHA, snapshot và checksum đã xác minh.

## Artefact tham chiếu

- Audit: `reports/audit_60_trajectories.csv`, `reports/audit_adjudication.csv`, `reports/audit_exclusions.json`
- OFAT: `reports/ofat_attribution.csv`, `reports/ofat_commentary.md`, `reports/waterfall_gap.png`
- Baseline: `reports/baseline_metrics.json`, `reports/failure_breakdown.csv`, `reports/failure_priority.csv`
- Preflight: `reports/preflight.json`
- Ghi chú audit thủ công: `reports/manual_audit_notes.md`
- Run logs: `runs/`
