# Meta Instagram Graph API 0원 자동 발행 1회 설정 가이드 (약 10분)

Lumino Seoul의 `scripts/ig_publish.py`는 **공식 Meta Instagram Graph API (`v21.0`)**만 사용하며, 추가 유료 툴 없이 GitHub Pages(`https://latte-lover.github.io/lumino-seoul/`)를 공개 미디어 CDN으로 활용해 캐러셀·릴스를 자동 발행합니다.

---

## 1단계. Instagram 프로페셔널 계정 & Facebook 페이지 연결 (2분)

1. Instagram 앱 (`@scnd_life_forme`) → **설정 및 활동** → **계정 유형 및 도구** → **프로페셔널 계정으로 전환** (크리에이터 또는 비즈니스 선택).
2. 본인 소유의 **Facebook 페이지** 1개(없으면 1분 만에 생성)를 Instagram 계정과 연결합니다.
   - Instagram 설정 → **계정 센터** 또는 **비즈니스/크리에이터 도구** → Facebook 페이지 연결.

---

## 2단계. Meta for Developers 앱 생성 (3분)

1. [Meta for Developers](https://developers.facebook.com/) 로그인 → **내 앱** → **앱 만들기**.
2. 앱 유형: **기타(Other)** → **비즈니스(Business)** 선택 → 앱 이름 예: `Lumino Seoul Auto Publisher`.
3. 앱 대시보드에서 **Instagram Graph API** (또는 **Facebook Login for Business**) 추가.
4. 좌측 상단 **도구(Tools)** → **Graph API 탐색기(Graph API Explorer)** 열기.
5. 우측 패널에서 방금 만든 앱 선택 후 **사용자 토큰 받기(Get User Access Token)** 클릭, 아래 권한 4개 체크 후 토큰 발급:
   - `instagram_basic`
   - `instagram_content_publish`
   - `pages_show_list`
   - `pages_read_engagement`

---

## 3단계. `IG_USER_ID` 조회 & 60일 Long-Lived Token 발급 (4분)

### ① 60일 장기 토큰(Long-Lived Token)으로 교환
Graph API Explorer에서 받은 단기 토큰(`SHORT_TOKEN`)과 **앱 설정 → 기본 설정**의 `APP_ID`, `APP_SECRET`으로 아래 명령 1회 실행:

```bash
curl -G "https://graph.facebook.com/v21.0/oauth/access_token" \
  --data-urlencode "grant_type=fb_exchange_token" \
  --data-urlencode "client_id=YOUR_APP_ID" \
  --data-urlencode "client_secret=YOUR_APP_SECRET" \
  --data-urlencode "fb_exchange_token=YOUR_SHORT_TOKEN"
```

응답 JSON의 `"access_token"` 값이 **60일간 유효한 `IG_ACCESS_TOKEN`**입니다. (만료 전 50일쯤 같은 교환 명령으로 0원 갱신 가능)

### ② `IG_USER_ID` 확인
```bash
# 1) 연결된 Facebook Page ID 조회
curl -s "https://graph.facebook.com/v21.0/me/accounts?access_token=YOUR_LONG_TOKEN"

# 2) 해당 Page에 연결된 Instagram Business Account ID(= IG_USER_ID) 조회
curl -s "https://graph.facebook.com/v21.0/YOUR_PAGE_ID?fields=instagram_business_account&access_token=YOUR_LONG_TOKEN"
```

응답의 `instagram_business_account.id` 숫자 문자열이 **`IG_USER_ID`**입니다.

---

## 4단계. 로컬 `.env` 설정 및 안전 검증 (1분)

가장 권장하는 위치는 Git 저장소 바깥의 **`~/.config/lumino-seoul/.env`**입니다. 이 위치에 저장해 두면 모든 Orca 워크트리와 정기 자동화 스케줄 실행에서 Git 폴더를 건드리지 않고도 동일한 인증 정보를 자동으로 불러옵니다.

```bash
mkdir -p ~/.config/lumino-seoul
cp .env.example ~/.config/lumino-seoul/.env
chmod 600 ~/.config/lumino-seoul/.env
# ~/.config/lumino-seoul/.env 파일에 IG_USER_ID, IG_ACCESS_TOKEN 입력
```

> 참고: `--env-file` 옵션을 별도로 지정하지 않으면 `scripts/ig_publish.py`는 다음 순서로 첫 번째 존재하는 파일을 자동 탐색합니다 (이미 설정된 환경 변수는 절대 덮어쓰지 않습니다):
> 1. 저장소 루트 `.env` (`REPO_ROOT/.env`, `.gitignore`로 커밋 차단됨)
> 2. `~/.config/lumino-seoul/.env` **(권장 기본 경로)**
> 3. `~/orca/projects/lumino-seoul/.env`

토큰 정상 여부 및 드라이런 검증:

```bash
# 1) 토큰 & 계정 연결 확인
python3 scripts/ig_publish.py --check-token

# 2) 다음 예약 포스트 드라이런 (실제 업로드 없이 URL 및 API 호출 내용 검증)
python3 scripts/ig_publish.py --dry-run --check-remote

# 3) 실제 1건 발행 (발행 후 content/published_log.json에 자동 기록되어 중복 방지)
python3 scripts/ig_publish.py --next
```

---

## 5단계. (선택) 0원 정기 스케줄 자동화 & 인바운드 DM 자동응답

### A. 주 3회 무인 자동 발행 (macOS cron 또는 GitHub Actions)
- **GitHub Actions (0원 무료 티어):** GitHub 저장소 `Settings → Secrets and variables → Actions`에 `IG_USER_ID`, `IG_ACCESS_TOKEN` 등록 후 `schedule: cron: '0 10 * * 1,3,5'`(한국시간 오후 7시) 워크플로우에서 `python3 scripts/ig_publish.py --next` 실행.
- **로컬 macOS:** `crontab -e`에 원하는 요일·시간으로 `cd /path/to/lumino-seoul && /usr/bin/python3 scripts/ig_publish.py --next` 등록.

### B. 0원 인바운드 댓글/DM 자동응답 (Airbnb 예약 링크 자동 발송)
스팸성 아웃바운드 DM은 Meta 정책 위반이므로 **절대 사용하지 않고**, 고객이 먼저 댓글이나 DM을 보냈을 때만 반응하는 **인바운드 자동응답**만 사용합니다:
1. **ManyChat 무료 플랜 (0원, 월 1,000명 컨택 무료):**
   - Instagram 계정 연동 → Trigger: *User comments on your Post or Reel* (키워드: `SEOUL`, `BOOK`, `PRICE`, `예약`, `预约`)
   - Action: 댓글 답글 *"Sent you the booking details!"* + DM 자동 발송:
     > Hi! Here are our flat-rate Seoul portrait tiers (Mini ₩89,000 / Cinematic ₩169,000 / Signature Alley & Cafe Mix ₩229,000 / Editorial ₩329,000 — 2–5 sneak peeks in 24h): https://www.airbnb.com/sv/lumino-seoul
2. **직접 구축 옵션 (0원):** Meta App에 `instagram_manage_comments`, `instagram_manage_messages` 권한과 Webhook을 연결해 Cloudflare Workers 무료 티어에서 키워드 매칭 시 Airbnb 예약 링크를 자동 회신할 수 있습니다.
