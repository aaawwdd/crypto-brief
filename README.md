# CRYPTO BRIEF (クリプトブリーフ) 설치·운영 안내서

해외 코인 뉴스를 **하루 3번(7:15 / 12:15 / 18:15)** 자동으로 모아서
AI가 일본어 3줄 요약과 뉴스 이미지를 만들고, 사이트에 자동으로 올려주는 시스템이에요.
**운영비 0원, 코딩 지식 없이** 아래 순서대로 따라 하면 돼요.

- 필수: 1~6단계 (약 30~40분) → 사이트가 열리고 자동 업데이트가 시작돼요
- 권장: 7단계 AI 이미지 (10분)
- 나중에: 8단계부터는 사이트가 자리 잡은 뒤에 해도 돼요

---

## 전체 구조

```
GitHub (저장 + 자동 실행, 무료)              Cloudflare (무료)
 ├ 하루 3번 자동 실행                         ├ Pages: 사이트 공개
 ├ 뉴스 수집 → 광고성·중복 기사 제외           └ Workers AI: 뉴스 이미지 생성
 ├ Gemini AI로 일본어 요약 (무료)
 ├ 뉴스 이미지 생성 + 실제 시세 표시
 ├ 사이트 페이지 생성 ───────────→ 자동 공개
 └ 뉴스를 파일로 영구 저장
```

| 항목 | 비용 |
|---|---|
| GitHub (저장·자동 실행) | 0원 (Public 저장소) |
| Cloudflare Pages (사이트) | 0원 |
| Gemini (요약, 하루 3회 호출) | 0원 (무료 등급) |
| Workers AI (이미지, 하루 최대 18장) | 0원 (무료 한도: 하루 약 170장) |
| 도메인 | 선택 사항. 연 1~2천 엔 |

---

## 1단계. GitHub 저장소 만들고 파일 올리기

1. https://github.com 가입 → 오른쪽 위 **+** → **New repository**
   - Repository name: `crypto-brief` / **Public** / README **Off** → **Create repository**
2. **uploading an existing file** 클릭
3. zip을 푼 폴더 안의 **파일 23개를 전부** 선택해서 끌어다 놓기 (또는 choose your files로 전부 선택)
   - 폴더가 없는 구조라서 어떤 방법으로 올려도 괜찮아요.
4. **Commit changes**

### 자동 실행 설정 파일 만들기 (꼭 필요)
자동 실행 설정은 정해진 위치(`.github/workflows/`)에 있어야 해서 직접 만들어야 해요.
1. 저장소 화면에서 **Add file** → **Create new file**
2. 파일 이름 칸에 정확히 `.github/workflows/update.yml` 입력
   (`/` 를 입력하면 폴더가 자동으로 만들어져요)
3. 저장소의 `workflow-setup.txt` 를 열어서 내용을 **전부 복사** → 큰 입력 칸에 붙여 넣기
   (파일 화면 오른쪽 위의 복사 아이콘을 누르면 전체가 복사돼요)
4. **Commit changes...** → 다시 **Commit changes**

## 2단계. Gemini AI 키 받기 (무료)

1. https://aistudio.google.com 에 구글 계정으로 로그인
2. **Get API key** → **Create API key**
3. 나온 키를 복사해 두기. **비밀번호처럼 다른 사람에게 보여주면 안 돼요.**

## 3단계. GitHub에 키 등록하기

1. 저장소 **Settings** → 왼쪽 **Secrets and variables** → **Actions**
2. **New repository secret**
   - Name: `GEMINI_API_KEY`
   - Secret: 2단계의 키
3. **Add secret**

## 4단계. 처음 한 번 직접 실행하기

1. 저장소 위쪽 **Actions** 탭 (처음이면 활성화 버튼을 눌러요)
2. 왼쪽 **ニュース自動更新** → 오른쪽 **Run workflow** → 초록 버튼
3. 2~4분 뒤 초록 체크 ✅ 가 뜨면 성공 (`public`, `content`, `data` 폴더가 자동으로 생겨요)
   - 빨간 ❌ → 눌러서 로그를 확인하고 아래 "문제 해결"을 보세요.

## 5단계. Cloudflare Pages로 사이트 공개하기

1. https://dash.cloudflare.com 무료 가입
2. **Workers & Pages** → **Create** → **Pages** 탭 → **Connect to Git**
   (Workers가 아니라 **Pages** 인지 확인)
3. GitHub 연결 → `crypto-brief` 저장소 선택
4. 빌드 설정
   - Framework preset: **None**
   - Build command: **비워두기**
   - Build output directory: `public`
5. **Save and Deploy** → `https://crypto-brief-xxx.pages.dev` 같은 주소가 생겨요 🎉

## 6단계. 사이트 주소 적어 넣기

1. GitHub에서 `config.json` 열기 → ✏️ 편집
2. `"site_url"` 을 5단계의 주소로 바꾸기 (예: `"https://crypto-brief-xxx.pages.dev"`)
3. **Commit changes**

이제부터 하루 3번 자동으로 갱신돼요.

---

## 7단계. AI 뉴스 이미지 켜기 (권장, 무료)

이 설정을 안 해도 사이트는 동작해요. 그때는 카테고리별 디자인 이미지가 대신 나와요.

1. **Account ID 복사**: Cloudflare 대시보드 → **Workers & Pages** 화면 오른쪽에 있는 **Account ID** 복사
2. **API 토큰 만들기**: 오른쪽 위 사람 아이콘 → **My Profile** → **API Tokens** → **Create Token**
   → 템플릿 목록에서 **Workers AI** 옆 **Use template** → **Continue to summary** → **Create Token** → 토큰 복사
3. GitHub **Settings → Secrets and variables → Actions** 에 두 개 추가
   - `CF_ACCOUNT_ID` : 1번 값
   - `CF_API_TOKEN` : 2번 값
4. 4단계처럼 **Run workflow** 로 확인 → 로그에 `AI画像: ON` 이 보이면 성공

**이미지 규칙 (자동 적용)**
- 실존 인물은 그리지 않아요. AI가 인물을 넣으려고 하면 자동으로 안전한 이미지로 바뀌어요.
- 이미지 안의 변동률(예: −6.40%)은 기사 작성 시점의 **실제 데이터**예요.
- 이미지 아래와 이미지 안에 "AI 생성"이라고 표시돼요.
- 사용하는 모델(FLUX.1 schnell)은 상업적으로 사용할 수 있는 라이선스예요.

**저장 공간**: 이미지는 저장소의 `images/` 폴더(자동 생성)에 저장되고, **90일 지난 이미지는 자동으로 지워져요** (`config.json` 의 `image_keep_days`). 지워진 기사는 디자인 이미지로 자동 전환돼요.

---

## 8단계. 구글 검색에 등록 (방문자 늘리기의 핵심)

1. https://search.google.com/search-console 접속 → **URL 접두어** 에 사이트 주소 입력
2. 확인 방법에서 **HTML 태그** 선택 → `content="…"` 안의 값만 복사
3. `config.json` 의 `"google_site_verification"` 에 붙여 넣고 Commit → 다음 업데이트 후 **확인** 클릭
4. 왼쪽 **Sitemaps** 에 `sitemap.xml` 과 `sitemap-news.xml` 두 개 제출

사이트는 이미 다음 기능을 갖추고 있어요.
- 구글 뉴스용 사이트맵, 뉴스 기사 구조화 데이터
- 구글 Discover(안드로이드·구글 앱 피드)에 큰 이미지로 노출되도록 설정
- X·LINE 공유 시 큰 이미지 카드 표시

## 9단계. 방문자 수 보기 (무료, 쿠키 없음)

1. Cloudflare 대시보드 → **Analytics & Logs** → **Web Analytics** → **Add a site**
2. 사이트 주소 입력 → 나오는 코드 안의 `"token": "…"` 값 복사
3. `config.json` 의 `"cf_web_analytics_token"` 에 붙여 넣기

## 10단계. 광고 붙이기 (忍者AdMax: 심사 없음)

1. https://www.ninja.co.jp/admax/ 가입 → 광고 틀 만들기 → 광고 태그 복사
2. GitHub에서 `ad.html` 편집 → **안의 내용을 전부 지우고** 광고 태그만 붙여 넣기 → Commit
3. 기사 목록 6개마다, 기사 본문, 사이드바에 자동으로 표시돼요.

## 11단계. X(트위터) 계정 연결

X 계정을 만들었다면 `config.json` 의 `"x_account"` 에 계정 이름(@ 없이)을 넣어요.
공유 버튼에 계정이 붙고, 푸터에 팔로우 링크가 생겨요.

---

## 사이트 기능 한눈에 보기

| 기능 | 설명 |
|---|---|
| 흐르는 시세 티커 | 방문자 브라우저가 2분마다 최신 가격으로 갱신. 마우스를 올리면 멈춤 |
| TOP STORY | 최신 업데이트 중 **가장 중요한 기사**가 자동으로 맨 위에 |
| 重要 배지 | 시장 전체나 일본 규제에 관련된 큰 뉴스에 자동 표시 |
| 3줄 요약 + なぜ重要? + 用語メモ | 초보자도 이해할 수 있는 구성. 구글이 좋아하는 "독자적인 가치" |
| 朝・昼・夜のまとめ | 하루 3번, 시장 흐름 요약 + 실제 변동률 그래프 |
| 相場 페이지 | "ビットコイン 価格" 같은 검색어로 들어오는 입구 |
| 검색 | 지난 뉴스 키워드 검색 |
| 공유 버튼 | X / LINE / はてブ / 링크 복사 |
| "3時間前" 표시 | 기사 시간이 상대 시간으로 표시 |
| 홈 화면에 추가 | 스마트폰에서 앱처럼 사용 가능 |
| 자동 품질 관리 | 광고성 기사·중복 기사·36시간 지난 뉴스 제외, 과장 제목 보정, 매수 권유 표현 차단 |

---

## 운영 팁 (하루 5분)

- **하루 한 번 사이트 훑어보기**: AI 요약은 원문 전체가 아니라 제목과 소개글로 만들어서 가끔 틀릴 수 있어요.
- **잘못된 기사 고치기**: GitHub `content/년/월/` 폴더에서 해당 파일을 열어 ✏️ 수정하거나 🗑 삭제 → 다음 업데이트 때 반영돼요.
- **실패 알림**: 자동 실행이 실패하면 GitHub가 가입한 이메일로 알려줘요. 하루 이틀 실패해도 사이트는 그대로 유지돼요.
- **뉴스 출처 바꾸기**: `config.json` 의 `feeds` 에 RSS 주소를 추가하거나 삭제해요.

## 이름을 바꿀 때

`config.json` 의 `site_name`, `site_name_ja`, `site_tagline` 을 바꾸면 로고, 뉴스 이미지, 페이지 전체에 반영돼요.
SNS 기본 공유 이미지(`og-default.jpg`)와 아이콘(`icon-*.png`, `apple-touch-icon.png`)은 이미지 파일이라 따로 바꿔야 해요.

## 방문자가 많아지면 (나중에)

방문자가 늘고 저장소가 커지면(GitHub 저장소 크기가 1GB에 가까워지면) 이미지를 **Cloudflare R2** 로 옮기세요.
- R2 무료 범위: 저장 10GB (이미지 약 15만 장)
- 처음 R2를 켤 때 Cloudflare가 **카드 등록을 요구할 수 있어요.** 무료 범위 안에서는 청구되지 않아요.
- R2 공개 주소(r2.dev)는 테스트용이고 요청 수 제한이 있어서, 이때는 **도메인 구입 후 R2에 연결**하는 걸 추천해요.

설정 방법:
1. R2에서 버킷 생성 → 공개 주소(또는 내 도메인) 연결
2. R2 API 토큰 생성 → GitHub Secrets 에 `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` 추가
3. `config.json` 의 `"image_base_url"` 에 공개 주소 입력 (예: `https://img.example.com`)
4. 기존 `images/` 폴더의 이미지는 같은 경로로 R2에 업로드

---

## 자주 바꾸는 설정 (`config.json`)

| 항목 | 의미 |
|---|---|
| `max_articles_per_run` | 한 번에 올리는 최대 기사 수 (기본 6 → 하루 최대 18개) |
| `coins` | 시세 바·相場 페이지에 보여줄 코인 (CoinGecko ID) |
| `feeds` | 뉴스 출처 RSS |
| `update_times` | 화면 위에 보이는 업데이트 시간 문구. 실제 시간은 `.github/workflows/update.yml` 의 `cron` (일본 시간 −9시간) |
| `image_keep_days` | 이미지 보관 일수 (기본 90) |
| `gemini_model` | AI 모델 이름 |

---

## 문제 해결

| 증상 | 해결 |
|---|---|
| `GEMINI_API_KEY が設定されていません` | Secret 이름이 정확히 `GEMINI_API_KEY` 인지 확인 |
| `Gemini API エラー 404` | 모델 이름이 바뀌었을 수 있어요. AI Studio에서 현재 무료 모델 이름을 확인해 `gemini_model` 수정 |
| `Gemini API エラー 429` | 무료 한도 초과. 잠시 후 재실행하거나 `max_articles_per_run` 줄이기 |
| `AI画像: OFF` | `CF_ACCOUNT_ID`, `CF_API_TOKEN` 두 Secret 이 모두 있는지 확인 |
| `画像を作れませんでした … 401/403` | API 토큰이 Workers AI 권한으로 만들어졌는지 확인 |
| `git push` 실패 (403) | Settings → Actions → General → Workflow permissions 를 **Read and write** 로 |
| 사이트가 안 바뀜 | Cloudflare 대시보드에서 배포 기록 확인. 출력 폴더가 `public` 인지 확인 |
| 특정 뉴스 사이트만 `取得できませんでした` | 그 사이트가 일시적으로 막은 것. 나머지로 계속 동작해요 |

---

## 라이선스 메모

- `Inter-Bold.otf`, `Inter-ExtraBold.otf` 는 SIL Open Font License 1.1 (`OFL.txt`) 로 배포되는 무료 폰트예요.
- 뉴스 요약은 원문 번역이 아니라 독자 요약이며, 모든 기사에 출처와 원문 링크를 표시해요.
