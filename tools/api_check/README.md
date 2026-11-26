# API 확인 스크립트

데이터 소스 정리 문서에 적은 OpenDART API들이 실제로 어떤 값을 주는지 확인합니다. endpoint 이름이 맞는지, 분기보고서에서도 값이 오는지, 응답이 토큰으로 얼마나 되는지를 한 번에 봅니다.

## 준비

- Python 3.8 이상만 있으면 됩니다. 추가 설치는 필요 없습니다.
- OpenDART 인증키 (필수)
- 한국은행 ECOS 인증키 (선택)

## 실행

```bash
# 1. 키 파일 만들기
cp .env.example .env          # Windows PowerShell: Copy-Item .env.example .env
# 2. .env 를 열어 DART_API_KEY 입력
# 3. 실행
python check_apis.py
```

## 결과

| 파일 | 내용 |
| --- | --- |
| `results/summary.md` | API별 판정, 응답 필드, 3분기보고서 조회 결과, 호출별 상태, 공시검색 샘플, ECOS 지표 |
| `results/raw/*.json` | 호출마다 받은 원본 응답 |
| `cache/CORPCODE.xml` | 고유번호 목록 (다음 실행부터 재사용) |

`summary.md`의 판정은 세 가지입니다.

| 판정 | 뜻 |
| --- | --- |
| 정상 | 한 건 이상 데이터가 옴 |
| 데이터 없음 | 모두 `013`(조회된 데이터 없음). endpoint는 맞음 |
| 확인 필요 | HTTP 오류이거나 JSON이 아닌 응답. **endpoint 이름이 틀렸을 가능성**이 크므로 개발가이드에서 이름을 확인해 `check_apis.py`의 `APIS` 목록을 고쳐 주세요 |

## 호출량

- 기본 대상 6개 기업으로 약 250회입니다. OpenDART 일일 한도(약 2만 건)에 비해 작습니다.
- 처음 실행할 때만 고유번호 목록 ZIP(수 MB)을 받습니다.

## 주의

- `.env`는 공유하거나 커밋하지 마세요. 저장소 루트의 `.gitignore`에 `.env`, `results/`, `cache/`가 이미 들어 있습니다.
- 키는 요약 파일과 오류 메시지에서 가려지지만, `results/raw/`의 원본 응답은 그대로 저장되니 확인 후 공유하세요.
