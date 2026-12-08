"""Run the GMS Large Agent using only the selected Small evaluation files."""

import argparse
import hashlib
import sys
from pathlib import Path

from gms import (
    DEFAULT_MODEL, LARGE_DIR, MANIFEST_NAME, SMALL_DIR, GMSClient, RunError,
    check_fields, file_id, load_instructions, output_directory, read_batch, read_fields, read_markdown,
    repo_path, section, small_output, write_markdown,
)


def main():
    parser = argparse.ArgumentParser(description="한 배치의 Large Agent 평가를 SSAFY GMS로 실행합니다.")
    parser.add_argument("batch", help="Small 평가의 배치 ID 또는 test/SmallOutput 아래의 배치 폴더 경로")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="GMS 모델 ID")
    args = parser.parse_args()

    selection = Path(args.batch)
    if selection.name == args.batch:
        selection = SMALL_DIR / file_id(args.batch, "배치 ID", allow_hangul=True)
    small_directory = selection.resolve()
    if small_directory.parent != SMALL_DIR.resolve() or not small_directory.is_dir():
        raise RunError("test/SmallOutput 아래에 있는 Small 평가 배치 폴더를 지정하세요.")
    batch_id = file_id(small_directory.name, "배치 ID", allow_hangul=True)
    batch = read_markdown(small_directory, small_directory / MANIFEST_NAME)
    metadata, entries = read_batch(batch, batch_id)
    instructions = load_instructions("Large_Agent_프롬프트.md")
    destination = LARGE_DIR / (batch_id + ".md")

    with output_directory(LARGE_DIR):
        if destination.exists() or destination.is_symlink():
            raise RunError("이미 Large 결과가 있습니다. 재실험에는 새 배치 ID를 사용하세요.")
        documents = [batch.rstrip()]
        for company, entry in entries.items():
            if entry.status != "COMPLETED":
                continue
            path = small_output(batch_id, entry.evaluation_id)
            try:
                evaluation = read_markdown(small_directory, path)
                check_fields(read_fields(section(evaluation, "평가 정보")), {
                    "기업 ID": company, "평가 ID": entry.evaluation_id, "스냅샷 ID": entry.snapshot_id, **metadata,
                })
                documents.append(f"### {repo_path(path)}\n\n{evaluation.rstrip()}")
            except (OSError, RunError, UnicodeError):
                documents.append(f"### {repo_path(path)}\n\n실행자 검증 결과: 문서를 연결하거나 읽을 수 없어 REVIEW_REQUIRED.")
        result = GMSClient(args.model).complete(instructions, "\n\n---\n\n".join(documents))
        fingerprint = hashlib.sha256(instructions.encode("utf-8")).hexdigest()
        result = result.replace(
            "\n## 배치 요약\n",
            f"\n## 배치 요약\n\n- Large 모델: {args.model}\n- Large 프롬프트 지문: {fingerprint}\n",
            1,
        )
        write_markdown(destination, result)
        print("완료 " + repo_path(destination))


if __name__ == "__main__":
    try:
        main()
    except (RunError, OSError, UnicodeError) as error:
        sys.exit(str(error))
