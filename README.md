# INTERS 트렌드 템플릿 트래커

마크 미너비니의 트렌드 템플릿 8개 조건으로 미국 상장 종목(시총 $50M 이상)을 스캔하는 웹페이지입니다. 링크만 열면 되고, 서버가 없어서 잠들거나 꺼지지 않습니다.

## 어떻게 돌아가나

- **계산:** GitHub Actions가 정해진 시간에 자동으로 스캔합니다.
- **저장:** 결과는 저장소의 `data` 브랜치에 저장됩니다. 매번 덮어써서 저장소 용량이 불어나지 않습니다. **`data` 브랜치는 지우거나 고치지 마세요.**
- **게시:** 스캔이 끝나면 GitHub Pages가 `docs` 폴더의 웹페이지와 결과 데이터를 함께 인터넷에 올립니다.

## 파일 구성

| 파일 | 역할 |
| --- | --- |
| `docs/index.html` | 웹페이지 (화면은 이 파일 하나) |
| `trend_scan.py` | 매일 실행되는 스캔 작업 |
| `universe_seed.json` | 2026-12-12에 받은 Nasdaq 종목 목록 (주식 수·섹터·산업). Nasdaq이 막힌 날 사용 |
| `sectors.json` | 종목별 상세 섹터, 산업 묶음, 같은 섹터와의 상관계수. 섹터를 바꾸려면 `tickers`에서 그 종목의 섹터 이름을 고침 |
| `requirements.txt` | 스캔에 필요한 파이썬 패키지 |
| `.github/workflows/pages.yml` | 자동 실행 일정과 순서 |

## 처음 설정하기 (한 번만)

순서대로 하면 중간에 빨간 X(실패)가 뜨지 않습니다.

**1. 새 저장소 만들기**
GitHub 오른쪽 위 `+` → `New repository`. 이름은 `inters-trend`처럼 짓고 **Public**으로 만듭니다. (무료 GitHub Pages는 Public 저장소에서만 됩니다.)

**2. GitHub Pages 켜기**
새 저장소의 `Settings` → 왼쪽 `Pages` → `Build and deployment`의 `Source`를 **GitHub Actions**로 바꿉니다. 저장 버튼은 따로 없습니다.

**3. 실행 권한 열기**
`Settings` → 왼쪽 `Actions` → `General` → 맨 아래 `Workflow permissions`에서 **Read and write permissions**를 고르고 `Save`를 누릅니다.

**4. 파일 올리기**
압축을 푼 폴더 **안의** 파일과 폴더를 저장소에 끌어다 놓고 `Commit changes`를 누릅니다. 폴더째 올리면 안 됩니다. 올린 뒤 저장소 첫 화면에 `docs` 폴더, `.github` 폴더, 파이썬 파일들이 같은 층에 보여야 합니다.
`.github` 폴더가 안 보이면(숨김 폴더라 자주 빠집니다) `Add file` → `Create new file`을 누르고, 이름 칸에 `.github/workflows/pages.yml`을 입력한 뒤 이 문서 맨 아래의 내용을 붙여 넣고 저장합니다.

**5. 첫 스캔 확인**
파일을 올리면 첫 스캔이 자동으로 시작됩니다. `Actions` 탭에서 `build`와 `deploy` 둘 다 초록 체크가 뜰 때까지 10~20분 기다립니다. 안 보이면 왼쪽 `트렌드 템플릿 트래커 자동 갱신` → `Run workflow`를 누릅니다.

**6. 주소 공유**
`Settings` → `Pages` 맨 위에 `https://아이디.github.io/inters-trend/` 같은 주소가 나옵니다. 이 주소를 단톡방에 공유하면 끝입니다.

**7. 예전 Streamlit 앱 정리 (선택)**
새 페이지가 잘 열리는 걸 확인한 뒤, share.streamlit.io에서 예전 앱의 점 세 개 메뉴 → `Delete`로 지웁니다. 예전 저장소도 필요 없으면 그 저장소의 `Settings` 맨 아래 `Delete this repository`로 지울 수 있습니다.

## 자동 갱신 일정

- 화~토 오전 7시 30분(한국 시간), 미국장 마감 뒤에 자동으로 스캔합니다. 한 번에 10~20분 걸립니다.
- 저장소의 파일을 올리거나 고쳐도 바로 다시 스캔합니다.
- 주말과 미국 휴장일 다음 날에는 결과가 바뀌지 않을 수 있습니다.
- 스캔이 실패하면 페이지는 마지막으로 성공한 결과를 그대로 보여 줍니다. 오류 화면이 뜨지 않습니다.
- Nasdaq 종목 목록이 막히면 nasdaqtrader.com 전체 상장 목록으로 스캔합니다. 시가총액은 마지막으로 받은 Nasdaq 목록(처음에는 `universe_seed.json`)의 주식 수에 새 주가를 곱해 계산하고, 업종 이름도 그 목록에서 가져옵니다. 그 목록에 없는 후보 종목만 Yahoo에서 받아 채우고, 받은 정보는 `data` 브랜치에 90일 동안 보관해 다시 씁니다. 이때 페이지에 안내와 Nasdaq 실패 이유가 표시됩니다.

## 문제가 생기면

- **Actions에 빨간 X가 떴을 때:** 실패한 실행 → `build` → 빨간 X가 붙은 단계를 펼쳐 마지막 줄을 확인합니다. `스캔 실패:`로 시작하는 문장이 원인입니다.
- **`deploy` 단계에서 Pages 관련 오류:** 2번(Source를 GitHub Actions로)이 빠진 경우입니다. 설정한 뒤 `Re-run all jobs`를 누릅니다.
- **`데이터 저장` 단계에서 권한 오류(403):** `Settings` → `Actions` → `General` → `Workflow permissions`를 `Read and write permissions`로 바꾸고 다시 실행합니다.
- **페이지에 "데이터가 오래 갱신되지 않았습니다" 안내가 뜰 때:** `Actions` 탭에서 최근 실행이 실패했는지 확인합니다. 공개 저장소는 60일 동안 활동이 없으면 GitHub이 자동 실행을 멈출 수 있는데, 그러면 알림 메일이 오고 `Actions` 탭의 `Enable workflow` 버튼으로 다시 켤 수 있습니다.
- **화면이 예전 모습 그대로일 때:** `Ctrl + Shift + R`(맥은 `Cmd + Shift + R`)로 새로고침합니다.
- **다시 실행할 때:** `Re-run`은 실패했던 그때 파일로 다시 돌리므로, 고친 내용을 반영하려면 왼쪽 워크플로 이름 → `Run workflow`로 새로 실행합니다.

## 웹페이지만 고치고 싶을 때

`docs/index.html`을 고쳐서 올리면 다시 스캔한 뒤 10~20분 안에 새 화면으로 게시됩니다.

## 데이터 출처와 한계

- **주가: Yahoo Finance.** 개인 용도 전제의 데이터이므로 외부에 따로 게시하는 일은 피해 주세요.
- **RS:** IBD 상대강도 점수를 재현한 근사치입니다. 최근 3개월 수익률에 40%, 6·9·12개월에 각 20% 가중치를 준 뒤 스캔 종목 안에서 1~99 백분위로 환산합니다.
- 200일선과 12개월 RS 계산에 1년치 주가가 필요해서 상장 1년 미만 종목은 제외됩니다.
- 동아리 내부 학습용이며, 데이터와 링크는 개인 공부 목적으로만 사용해 주세요.

## 부록: `.github/workflows/pages.yml` 내용

`.github` 폴더가 업로드되지 않았을 때 이 내용을 그대로 복사해서 파일을 만듭니다.

```yaml
name: 트렌드 템플릿 트래커 자동 갱신

on:
  schedule:
    - cron: "30 22 * * 1-5"     # 화~토 07:30 (한국 시간), 미국장 마감 뒤
  workflow_dispatch: {}          # Actions 탭에서 'Run workflow'로 바로 실행
  push:
    branches: [main]             # 파일을 올리거나 고치면 바로 스캔하고 다시 게시

permissions:
  contents: write
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: false

jobs:
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 90
    steps:
      - uses: actions/checkout@v4

      - name: 지난 데이터 불러오기
        run: |
          mkdir -p state
          if git fetch --depth=1 origin data 2>/dev/null; then
            git archive FETCH_HEAD | tar -x -C state
            echo "지난 데이터를 불러왔습니다."
          else
            echo "저장된 데이터가 없습니다. (첫 실행)"
          fi

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: 패키지 설치
        run: pip install -r requirements.txt

      - name: 스캔 실행
        run: python trend_scan.py state

      - name: 데이터 저장
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          cd state
          rm -rf .git
          git init -q -b data
          git add -A
          git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" commit -q -m "데이터 갱신 $(date -u +%F)"
          git push -q -f "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" data

      - name: 웹페이지 묶기
        run: |
          mkdir -p _site/data
          cp -r docs/. _site/
          cp -r state/. _site/data/
          rm -rf _site/data/.git

      - uses: actions/upload-pages-artifact@v3
        with:
          path: _site

  deploy:
    needs: build
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    steps:
      - id: deployment
        uses: actions/deploy-pages@v4
```
