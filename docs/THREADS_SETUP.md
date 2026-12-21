# Meta Threads API (v1.0) 0원 자동 발행 5분 설정 가이드

Lumino Seoul의 `scripts/threads_publish.py`는 **공식 Meta Threads API (`v1.0`, `https://graph.threads.net/v1.0`)**와 Python 3 표준 라이브러리만 사용해 0원으로 깔끔한 에디토리얼 사진(`IMAGE` / `CAROUSEL`)과 짧은 스토리텔링 글(`TEXT`, 500자 이하)을 자동 발행합니다.

본인 계정(`@scnd_life_forme`)에만 발행하는 용도는 **Threads 테스터(Threads Tester) 등록만으로 App Review(앱 검수) 없이 즉시 사용**할 수 있습니다.

---

## 1단계. Meta for Developers에서 Threads API 사용 사례 추가 (1분 30초)

1. [Meta for Developers](https://developers.facebook.com/) 로그인 → **내 앱(My Apps)** 열기.
   - 기존 Lumino Seoul 앱에 추가하거나 **앱 만들기(Create App)** → 사용 사례에서 **Threads API 액세스(Access the Threads API)** 선택.
2. 좌측 메뉴 **사용 사례(Use cases)** → **Threads API** → **맞춤설정(Customize)** 클릭.
3. 아래 기본 권한 2개가 추가되어 있는지 확인합니다:
   - `threads_basic`
   - `threads_content_publish`

---

## 2단계. `@scnd_life_forme`를 Threads 테스터로 추가 & 수락 (1분 30초)

> **핵심:** 본인 계정을 **Threads 테스터**로 추가하고 수락하면 **App Review(앱 검수) 없이** 라이브 발행이 바로 동작합니다.

1. Meta 앱 대시보드 좌측 메뉴 → **앱 역할(App roles)** → **역할(Roles)** 클릭.
2. **사람 추가(Add People)** → 역할에서 **Threads 테스터(Threads Tester)** 선택 → `@scnd_life_forme` 입력 후 추가.
3. **Threads 앱 또는 웹([threads.net](https://www.threads.net/))**에 `@scnd_life_forme` 계정으로 로그인:
   - **설정(Settings)** → **계정(Account)** → **웹사이트 권한(Website Permissions)** → **초대(Invites)** 탭 열기.
   - Meta 앱에서 온 테스터 초대 항목에서 **수락(Accept)** 클릭.

---

## 3단계. 60일 장기 Threads 토큰 발급 & `THREADS_USER_ID` 확인 (1분)

1. Meta 앱 대시보드 → **사용 사례(Use cases)** → **Threads API** → **맞춤설정(Customize)** → **설정(Settings)**으로 이동.
2. **사용자 토큰 생성기(User Token Generator)** 섹션에서 방금 수락한 `@scnd_life_forme` 옆 **토큰 생성(Generate Token)** 클릭.
3. 팝업 로그인/권한 승인 후 표시되는 **60일 장기 `THREADS_ACCESS_TOKEN`**을 복사합니다.
4. `THREADS_USER_ID`는 아래 명령으로 바로 확인할 수 있습니다(또는 먼저 토큰만 `.env`에 넣고 `--check-token`을 실행해도 `account.id`가 출력됩니다):

```bash
curl -s "https://graph.threads.net/v1.0/me?fields=id,username,name&access_token=YOUR_THREADS_TOKEN"
```

응답 JSON의 `"id"` 숫자 문자열이 **`THREADS_USER_ID`**입니다.

---

## 4단계. `~/.config/lumino-seoul/.env`에 키 추가 (30초)

Git 저장소 바깥의 공통 설정 파일인 **`~/.config/lumino-seoul/.env`**에 기존 `IG_*` 키와 함께 추가합니다.

```bash
mkdir -p ~/.config/lumino-seoul
touch ~/.config/lumino-seoul/.env
chmod 600 ~/.config/lumino-seoul/.env
```

`~/.config/lumino-seoul/.env` 파일 하단에 아래 두 줄을 추가합니다:

```dotenv
THREADS_USER_ID=여기에_숫자_ID_입력
THREADS_ACCESS_TOKEN=여기에_60일_토큰_입력
```

> 참고: `--env-file`을 생략하면 `scripts/threads_publish.py`는 `scripts/ig_publish.py`와 동일한 순서로 첫 번째 존재하는 `.env` 파일을 자동 로드하며, 이미 설정된 환경 변수(`os.environ`)는 절대 덮어쓰지 않습니다:
> 1. 저장소 루트 `.env` (`REPO_ROOT/.env`, `.gitignore`로 커밋 차단)
> 2. `~/.config/lumino-seoul/.env` **(권장 기본 경로)**
> 3. `~/orca/projects/lumino-seoul/.env`

---

## 5단계. 연결 확인, 드라이런, 발행 및 60일 토큰 0원 갱신 (30초)

```bash
# 1) 토큰 & Threads 계정 연결 확인 (토큰 원문은 절대 출력되지 않음)
python3 scripts/threads_publish.py --check-token

# 2) 발행 대기열 및 글자 수(<=500자) 확인
python3 scripts/threads_publish.py --list

# 3) 드라이런 검증 (글자 수 <=500자, 로컬·원격 이미지 URL 및 API 호출 계획 점검)
python3 scripts/threads_publish.py --dry-run --check-remote

# 4) 다음 미발행 포스트 1건 실제 발행 (content/threads_published_log.json에 자동 기록되어 중복 방지)
python3 scripts/threads_publish.py --next

# 5) 60일 만료 전 토큰 0원 갱신 (만료 기간만 출력, --write-env로 .env를 권한 600으로 안전 갱신)
python3 scripts/threads_publish.py --refresh-token --write-env
```

> **팁:** 45~50일마다 `python3 scripts/threads_publish.py --refresh-token --write-env`를 한 번 실행하면 만료 없이 계속 0원으로 유지됩니다.
