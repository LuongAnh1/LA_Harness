"""Chạy các bước chuẩn bị và kiểm chứng đã ghim cho run, rồi ghi kết quả vào báo cáo.

`policy.py` lấy hồ sơ repo mà run đã ghim.
`registry.py` đổi hồ sơ thành stage và bước chuẩn bị: lệnh, thư mục, môi trường và thời gian chờ.
`runner.py` chạy các bước đã ghim, gồm kiểm tra kiểu, unit test, database và end-to-end.
`unit_report.py` đưa báo cáo unit test của mọi công cụ về một mẫu chung.
`seed_spec.py` chạy một spec Playwright với dữ liệu riêng của từng case."""

from .registry import (
    VerificationPreparationSpec,
    VerificationStageSpec,
    resolve_verification_preparation_specs,
    resolve_verification_stage_specs,
)
from .runner import (
    VerificationResult,
    VerificationRunner,
    VerificationStageResult,
)

__all__ = [
    "VerificationResult",
    "VerificationRunner",
    "VerificationStageResult",
    "VerificationPreparationSpec",
    "VerificationStageSpec",
    "resolve_verification_preparation_specs",
    "resolve_verification_stage_specs",
]
