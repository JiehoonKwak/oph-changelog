import { preview } from "astro";
import { chromium } from "playwright";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { mkdir } from "node:fs/promises";
import assert from "node:assert/strict";
import { topics, workflows, fees, artifacts, events } from "../src/data.js";

const folder = process.env.CI
  ? join(tmpdir(), "oph-changelog-ui-verify")
  : join("..", "synced", "raw-cache", "ui-verify");
await mkdir(folder, { recursive: true });
const errors = [];
const browser = await chromium.launch();
const site = await preview({ server: { host: "127.0.0.1", port: 0 } });
try {
  for (const width of [1440, 390]) {
    const page = await browser.newPage({
      viewport: { width, height: width > 400 ? 1000 : 844 },
      locale: "ko-KR",
      colorScheme: "dark",
      baseURL: "http://127.0.0.1:" + site.port,
    });
    page.setDefaultTimeout(4500);
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });
    const fit = async () =>
      assert.equal(
        await page.evaluate(() => document.documentElement.scrollWidth),
        width,
        page.url(),
      );
    const visible = (selector) => page.locator(selector).isVisible();
    for (const path of [
      "/",
      "/changelog/",
      "/sources/",
      "/workflows/",
      ...topics.map((t) => "/topics/" + t.topic_id + "/"),
      ...workflows.map((w) => "/workflows/" + w.workflow_id + "/"),
    ]) {
      assert.equal((await page.goto(path)).status(), 200);
      const bodyText = await page.locator("body").innerText();
      assert.doesNotMatch(bodyText, /undefined|NaN|\{\{/);
      assert.doesNotMatch(
        bodyText,
        /4계층 정합 보드|괴리와 함정|종전 유지 숨기기|단순 이월만 있는 기록|행 클릭 시 세부 기준|안과 기준서|기타 분과/,
        "Rendered page must not contain banned translationese or UI meta-slop",
      );
      const slug = path.split("/").at(-2) || "home";
      const capture = [
        "home",
        "retina",
        "cataract-refractive",
        "sources",
        "changelog",
      ].includes(slug);
      for (const theme of ["light", "dark"]) {
        if (theme === "dark") await page.locator("#theme").click();
        assert.equal(
          await page.evaluate(
            () => getComputedStyle(document.documentElement).colorScheme,
          ),
          theme,
        );
        await fit();
        if (capture)
          await page.screenshot({
            path: join(folder, [width, theme, slug].join("-") + ".png"),
          });
        if (slug === "cataract-refractive") {
          for (const chart of ["daily-fee", "annual-points"])
            await page.locator(`section[aria-labelledby="${chart}"]`).screenshot({
              path: join(folder, [width, theme, chart].join("-") + ".png"),
            });
        }
      }
      if (path === "/") {
        assert(await visible("#home-matrix"));
        const consent = page.locator("#home-matrix tr.matrix-row", { hasText: "수술 전 설명과 동의" });
        assert.doesNotMatch(await consent.textContent(), /실손/, "Consent judgments are not insurance rulings");
        const lensCase = page.locator('#home-matrix .detail-row:has(a[href$="#phakic-iol-macular-hole"])');
        assert.equal(await lensCase.count(), 1, "A court case cited in two specialties needs one matrix row");
        assert.equal(await lensCase.locator('a[href$="#phakic-iol-macular-hole"]').count(), 2);
        assert.match(await page.locator(".front-main h1").innerText(), /1,037,190원.*139,400원/);
        const allRows = await page.locator("#home-matrix tr.matrix-row:visible").count();
        assert(allRows >= 4, "Home matrix should render multiple clinical rows");
        assert.equal(
          await page.locator("#home-matrix tr.detail-row:visible").count(),
          0,
          "Home matrix rows should stay collapsed by default (progressive disclosure)",
        );
        await page.check("#only-caution");
        const gapRows = await page.locator("#home-matrix tr.matrix-row:visible").count();
        assert(gapRows >= 2 && gapRows <= allRows, "Caution filter should keep only gap/denial rows");
        assert(
          await page.locator("#home-matrix tr.matrix-row:visible", { hasText: "백내장 DRG" }).isVisible(),
          "Court-warning cataract row must remain visible under caution filter",
        );
        await page.uncheck("#only-caution");
        await page.locator("#home-matrix tr.matrix-row").nth(1).click();
        assert.equal(
          await page.locator("#home-matrix tr.matrix-row").nth(1).getAttribute("aria-expanded"),
          "true",
        );
        const matrixText = await page.locator("#home-matrix").innerText();
        assert.doesNotMatch(matrixText, /급여 확인/, "Verified HIRA facts must not claim positive reimbursement blindly");
        assert(await page.locator("#home-matrix").evaluate(t =>
          t.getBoundingClientRect().width <= t.parentElement.clientWidth + 1));
        const visibleRows = page.locator("#home-matrix tr.matrix-row:visible");
        const firstRow = await visibleRows.first().innerText();
        await page.locator("#matrix-next").click();
        assert.notEqual(await visibleRows.first().innerText(), firstRow);
        assert(!(await visible(".detail-row:visible")));
        await page.locator('[data-mcat="other"]').click();
        await page.fill("#search", "FARGO");
        assert.equal(await visibleRows.count(), 1);
        assert.match(await visibleRows.first().innerText(), /일부 품목 취하.*일시 교정 목적/);
        assert.match(await visibleRows.first().innerText(), /렌즈 비급여 원칙.*검사료 미확인/);
        await page.locator('[data-mcat="retina"]').click();
        assert.equal(await visibleRows.count(), 0);
        await page.locator('[data-mcat="all"]').click();
        assert.equal(await visibleRows.count(), 1);
        for (const [term, note] of [
          ["DrNoon", /비급여 등재/],
          ["I0601001", /품목허가 취하/],
          ["Atropine 0.05%", /적응증 외/],
          ["아달리무맙", /적응증 삭제/],
        ]) {
          await page.fill("#search", term);
          assert.match((await visibleRows.allInnerTexts()).join(" "), note);
        }
        await page.fill("#search", "DrNoon");
        assert.equal(await visibleRows.count(), 1);
        assert.match(await visibleRows.innerText(), /DrNoon/);
        await page.fill("#search", "EyeArt");
        assert.equal(await visibleRows.count(), 1);
        assert.match(await visibleRows.innerText(), /EyeArt/);
        assert.doesNotMatch(await visibleRows.innerText(), /DrNoon/);
        await page.fill("#search", "파리시맙");
        const vial = visibleRows.filter({ hasText: "Vabysmo 바이알" }).filter({ hasText: "DME" });
        assert.match(await vial.innerText(), /자료 수록[\s\S]*기준 수록/);
        await page.fill("#search", "ss187");
        assert.equal(await visibleRows.count(), 1);
        assert.match(await visibleRows.innerText(), /행위코드 SS187.*13,662\.22점.*불인정 사례/s);
        assert.match(await visibleRows.locator("a").getAttribute("href"), /list_no=1492798/);
        await visibleRows.locator("td").first().click();
        const procedure = page.locator(".detail-row:visible");
        assert.match(await procedure.locator(".detail-v").first().innerText(), /SS187.*13,662\.22점/);
        assert.match(await procedure.innerText(), /이상두위/);
        await page.fill("#search", "S5121");
        assert.equal(await visibleRows.count(), 1);
        assert.match(await visibleRows.innerText(), /행위코드 S5121.*12,269\.40점/s);
        await visibleRows.locator("td").first().click();
        assert.match(await procedure.locator(".detail-v").first().innerText(), /12,269\.40점/);
        await page.fill("#search", "S5033");
        assert.match(await visibleRows.innerText(), /행위코드 S5033.*과거 자료.*2020-07-31/s);
        await visibleRows.locator("td").first().click();
        await procedure.locator('a[href="/topics/glaucoma/#act-s5033-2020"]').click();
        await page.waitForSelector("#act-s5033-2020:visible");
        assert.equal(await page.inputValue("#as-of"), "2020-07-31");
        await page.goto("/");
        await page.fill("#search", "S5033");
        await page.fill("#search", "");
        assert.equal(await page.locator("tr[data-historic]:visible").count(), 0);
        for (const [code, status] of [
          ["I0201001", /105,650원/],
          ["I0201003", /해당 코드 삭제/],
          ["I0201013", /급여 중지/],
        ]) {
          await page.fill("#search", code);
          const row = visibleRows.filter({ hasText: "재료코드 " + code });
          assert.equal(await row.count(), 1);
          assert.match(await row.innerText(), status);
          if (code === "I0201001") assert.doesNotMatch(await row.innerText(), /삭제|급여 중지/);
        }
        for (const code of ["653600321", "649508121"]) {
          await page.fill("#search", code);
          assert.equal(await visibleRows.count(), 1);
          const row = await visibleRows.innerText();
          assert(row.includes("제품코드 " + code), row);
          assert.match(row, /해당 코드 삭제/);
          assert.doesNotMatch(row, /상한 |자료 수록/);
        }
        await page.fill("#search", "글라졸에스");
        assert.equal(await visibleRows.count(), 1);
        assert.match(await visibleRows.innerText(), /글라졸에스 0\.3 mL[\s\S]*649508121/);
        await page.fill("#search", "유플라이마");
        assert(await visibleRows.count() > 0);
        assert.equal(await visibleRows.filter({ hasText: "도르졸라미드" }).count(), 0);
        await page.fill("#search", "도티몰");
        assert.equal(await visibleRows.count(), 2);
        const bottle = visibleRows.filter({ hasText: "643505711" });
        const tube = visibleRows.filter({ hasText: "643506031" });
        assert.match(await bottle.innerText(), /자료 수록[\s\S]*상한 11,789원/);
        assert.match(await tube.innerText(), /자료 수록[\s\S]*상한 763원/);
        await bottle.click();
        const bottleDetail = page.locator(".detail-row:visible");
        await bottleDetail.locator("summary").filter({ hasText: "관련 근거" }).click();
        const bottleNotes = await bottleDetail.innerText();
        assert.match(bottleNotes, /벤잘코늄염화물/);
        assert.doesNotMatch(bottleNotes, /643506031|0\.3 mL/);
        await page.fill("#search", "051500121");
        assert.equal(await visibleRows.count(), 1);
        assert.match(await visibleRows.innerText(), /051500121[\s\S]*상한 198,000원/);
        await visibleRows.click();
        const prices = await page.locator(".detail-row:visible").innerText();
        assert.match(prices, /298,000원에서 198,000원으로/);
        assert.doesNotMatch(prices, /051500171/);
        await page.fill("#search", "051500171");
        assert.match(await visibleRows.innerText(), /051500171[\s\S]*상한 198,000원/);
        await visibleRows.click();
        assert.match(await page.locator(".detail-row:visible").innerText(), /아필리부 프리필드시린지/);
        await page.fill("#search", "아일리아프리필드시린지 8 mg");
        const pfs = visibleRows.filter({ hasText: "RVO" }).first();
        assert.match(await pfs.innerText(), /급여 미확인/);
        await pfs.click();
        const detail = page.locator(".detail-row:visible");
        assert.match(await detail.innerText(), /8 mg|8mg/);
        await detail.locator(".detail-links a").first().click();
        assert(await visible("#hira-8"));
        await page.goto("/");
        await page.fill("#search", "2026-222");
        assert((await visibleRows.count()) > 0);
        assert(await visible('.directory a[href="/topics/retina/"]'));
        assert(await visible("#mohw-notice-2026-222"));
        await page.fill("#search", "");
        assert.equal(await page.locator("#subspecialty-directory a:visible").count(), 9);
        if (workflows.length > 0) {
          assert.equal(
            await page.locator("#workflow-directory a:visible").count(),
            workflows.length,
          );
        }
      } else if (path === "/changelog/") {
        // The IPL committee page only explains one of the changes in this notice.
        const notice = page.locator("#mohw-notice-2019-109 a[target='_blank']").first();
        assert.equal(await notice.getAttribute("href"), artifacts["mohw-2019-109-tests"].source_url);
        // A generated calculator response must not replace the underlying notice.
        assert.equal(
          await page.locator("#mohw-notice-2022-293 h2 a").getAttribute("href"),
          artifacts["mohw-2022-293-drg"].source_url,
        );
        assert((await page.locator(".rail-node").count()) >= 4, "Timeline rail should show milestones");
        await page.fill("#search", "2018-256");
        const toric = page.locator("#mohw-notice-2018-248");
        assert(await toric.isVisible());
        assert.equal(await page.locator("#mohw-notice-2018-256").count(), 0);
        assert.equal(await toric.locator(".files a").count(), 3);
        assert.match(await toric.locator("h2 a").getAttribute("href"), /list_no=346823&seq=1/);
        await page.fill("#search", "2026-261");
        assert(await visible("#mohw-notice-2026-261"));
        await page.locator('[data-cfilter="case"]').click();
        assert(!(await visible("#mohw-notice-2026-261")));
        assert.equal(await page.locator("#changelog-list > li:visible").count(), 0);
        await page.locator('[data-cfilter="notice"]').click();
        assert(await visible("#mohw-notice-2026-261"));
        await page.locator('[data-cfilter="all"]').click();
        await page.fill("#search", "");
        await page.locator('[data-cfilter="case"]').click();
        assert(await visible("#fss-multifocal-iol"));
        assert(await visible("#kca-multifocal-consent"));
        assert(!(await visible("#mohw-material-fx-2026-04")));
        await page.locator('[data-cfilter="notice"]').click();
        assert.match(
          await page.locator("#mohw-material-fx-2026-04:visible").innerText(),
          /보건복지부 치료재료 안내/,
        );
        await page.locator('[data-cfilter="all"]').click();
        await page.check("#hide-carry");
        await page.uncheck("#hide-carry");
        const drg = page.locator("#mohw-notice-2026-261");
        await drg.locator("summary").click();
        for (const n of ["12423", "12448"])
          assert(
            await drg
              .locator('a[href*="' + n + '"]')
              .first()
              .isVisible(),
          );
        await fit();
      } else if (slug === "retina") {
        await page.locator('[data-preset="2026-10-31"]').click();
        assert(await visible("#rvo-2024"));
        assert(!(await visible("#rvo-2026")));
        await page.locator('[data-preset="2026-11-01"]').click();
        assert(!(await visible("#rvo-2024")));
        assert.match(
          await page.locator("#rvo-2026:visible").innerText(),
          /CRVO/,
        );
        assert(await visible("#hira-8"));
        const review = page.locator('#mfds-a2-cnv-rvo .citations a:visible[href*="1MzLm3TEIBD"]');
        assert.deepEqual(
          await review.evaluateAll((links) => links.map((a) => a.hash)),
          ["#page=1", "#page=3"],
          "Keep both the indication and the review decision in a shared PDF locator",
        );
        await page.locator("#r-diff-fold summary").click();
        assert.match(await page.locator("#topic-diff-table").innerText(), /Eylea 2 mg/);
        assert.match(await page.locator("#r-diff-fold .warning").innerText(), /바이알·PFS 모두 미확인/);
        await page.check("#topic-hide-carry");
        assert(!(await visible("#topic-diff-table tr[data-carry='true']")));
        await page.uncheck("#topic-hide-carry");
        await page.selectOption("#indication", "proc:intravitreal_injection");
        const removed = page.locator("#listing-653600321-2023-55");
        assert.match(await removed.innerText(), /해당 코드 삭제/);
        assert.doesNotMatch(await removed.innerText(), /약제 상한금액|연결된 심의사례 없음/);
        await page.selectOption("#indication", "proc:oct");
        await page.fill("#as-of", "2023-08-31");
        const outcomes = page.locator("#oct-indications .cases");
        assert.match(await outcomes.innerText(), /인정 [1-9].*불인정 [1-9]/);
        await outcomes.locator("summary").click();
        assert(await outcomes.locator("a.warning").filter({ hasText: "사례 6" }).isVisible());
        await page.check("#known");
        assert(!(await visible("#oct-indications .cases details")));
        assert.match(await outcomes.innerText(), /연결된 심의사례 없음/);
        await page.fill("#as-of", "2024-03-29");
        assert(await visible("#oct-indications .cases summary"));
        await page.selectOption("#indication", "disease:rpe65_ird");
        const eligibility = page.locator(".guide article p").filter({ hasText: "장기 추적조사 이행 동의서" });
        assert.match(await eligibility.innerText(), /6개월.*감염.*황반 수술.*평생 한 번/);
        assert.equal(await eligibility.locator("a.note").getAttribute("href"), "#file-mohw-2024-20-drugs");
        const appeal = page.locator("p").filter({ hasText: "2025년 2월에 공개된 두 건" });
        assert.equal(await appeal.locator("a.note").getAttribute("href"), "#file-hira-rpe65-20250227");
        const luxturna = page.locator("#rpe65-coverage .cases");
        const decisions = luxturna.locator("summary");
        await page.fill("#as-of", "2024-03-28");
        assert.match(await luxturna.innerText(), /연결된 심의사례 없음/);
        await page.fill("#as-of", "2024-03-29");
        assert.equal(await decisions.innerText(), "심의 결과 · 승인 2건 · 불승인 1건");
        await decisions.click();
        assert.match(await luxturna.locator("a.warning:visible").innerText(), /시야를 측정하기 어려운 사유/);
        await page.fill("#as-of", "2025-02-26");
        assert.equal(await decisions.innerText(), "심의 결과 · 승인 5건 · 불승인 2건");
        await page.fill("#as-of", "2025-02-27");
        assert.equal(await decisions.innerText(), "심의 결과 · 승인 6건 · 불승인 2건 · 이의신청 기각 1건");
        await page.fill("#as-of", "2026-09-16");
        assert(!(await visible("#rpe65-response-202609")));
        await page.fill("#as-of", "2026-09-17");
        assert(await visible("#rpe65-response-202609"));
        const series = page.locator(".crosswalk article[id^=rpe65-response-]:visible");
        assert.deepEqual(await series.evaluateAll((items) => items.map((node) => node.dataset.from)),
          ["2024-10-31", "2025-08-29", "2026-03-31", "2026-09-17"]);
        assert.match(await series.first().locator(".citations").innerText(), /2024-10-31.*성과평가/);
        assert.equal(await decisions.innerText(), "심의 결과 · 승인 8건 · 불승인 3건 · 이의신청 기각 1건");
        await fit();
        await page.selectOption("#indication", "proc:vitrectomy");
        await page.fill("#as-of", "2026-01-01");
        const tariff = page.locator("#act-s5121-2026");
        assert.match(await tariff.innerText(), /12,269\.40점/);
        assert.equal(await tariff.locator('.citations a:visible[href*="apndBrdBltNo=11900"]').count(), 0);
        await page.fill("#as-of", "2026-01-02");
        assert.match(await tariff.innerText(), /심평원 수가파일 2026-01-02/);
        await page.fill("#as-of", "2026-03-04");
        assert(!(await visible("#vitrectomy-book-note")));
        await page.fill("#as-of", "2026-03-05");
        assert(await visible("#vitrectomy-book-note"));
        assert.match(await page.locator("#vitrectomy-book-note").innerText(), /12,269\.49점/);
        const feeBook = page.locator('#vitrectomy-book-note .citations a[href*="BZ202603053039374.pdf"]');
        // Printed page 582 is page 595 in the PDF.
        assert.match(await feeBook.innerText(), /PDF 595쪽/);
        assert.match(await feeBook.getAttribute("href"), /#page=595$/);
        assert.doesNotMatch(await tariff.innerText(), /12,269\.49/);
        await fit();
        await page.uncheck("#known");
        await page.selectOption("#indication", "disease:dme");
        await page.locator('[data-preset="2022-08-19"]').click();
        assert.doesNotMatch(await page.locator("#topic-brief").innerText(), /망막정맥폐쇄|CRVO/);
        assert(await visible("#dme-2022 .cases .warning"));
        await page.check("#known");
        assert(!(await visible("#dme-2022 .cases .warning")));
        assert(await visible("#dme-2022 aside .warning"));
        assert.doesNotMatch(await page.locator("#dme-2022").innerText(), /2024-08-30|725 μm/);
        assert.equal(await page.locator("#topic-brief .em-danger").count(), 0);
        assert(!(await visible(".changes .denial")), "Future 2024 denial box must hide on 2022 known-at cutoff");
        assert(!(await visible("#topic-diff-table")), "Future 2026 amendment diff must hide on 2022 known-at cutoff");
        const dmeCaseLink = page.locator('article p:has-text("725 μm") a.note[href="#file-hira-dme"]').first();
        assert(await dmeCaseLink.isVisible(), "DME denial paragraph must cite hira-dme case artifact");
        await dmeCaseLink.click();
        assert(await visible("#references li#file-hira-dme:target"));
        await fit();
      } else if (slug === "cornea-external") {
        for (const [seq, docket] of [["179821", "2014다22871"], ["179845", "2013다89662"]]) {
          const link = page.locator(`#investigational-eye-consent .citations a[href*="precSeq=${seq}"]`);
          assert((await link.textContent()).includes(docket), "Same-day decisions need distinct docket labels");
        }
        const pages = page.locator('#ipl-mz015-book .citations a:visible');
        assert.deepEqual(
          await pages.evaluateAll((links) => links.map((a) => a.hash)),
          ["#page=804", "#page=1409"],
          "IPL classification and method are on different pages of the same book",
        );
      } else if (slug === "oculoplastics-orbit") {
        await page.selectOption("#indication", "disease:lacrimal_drainage_disorder");
        const lacrimal = await page.locator("#topic-brief").innerText();
        assert.match(lacrimal, /누관스텐트 삽입술/);
        assert.match(lacrimal, /INNOSELF-L.*105,650원/);
        await page.check("#known");
        await page.fill("#as-of", "2013-04-01");
        assert.match(await page.locator("#lacrimal-i0201046-2013-04").innerText(), /96,610원/);
        await page.fill("#as-of", "2013-06-01");
        assert(!(await visible("#lacrimal-i0201046-2013-04")));
        assert(await visible("#lacrimal-i0201046-2013-06"));
        await page.selectOption("#indication", "proc:ophthalmic_ultrasound");
        const episode = page.locator("#eye-us-diagnostic-episode .citations");
        await page.fill("#as-of", "2026-11-04");
        assert.match(await episode.innerText(), /제2021-104호/);
        assert.doesNotMatch(await episode.innerText(), /제2026-230호/);
        await page.fill("#as-of", "2026-11-05");
        assert.match(await episode.locator('a[href*="list_no=1492447"]').innerText(), /제2026-230호/);
      } else if (slug === "pediatric-strabismus") {
        const strabCaseLink = page.locator('article p:has-text("고개를 기울인다는 기록") a.note[href="#file-hira-strabismus-20151028"]').first();
        assert(await strabCaseLink.isVisible(), "Strabismus denial paragraph must cite case artifact");
        await strabCaseLink.click();
        assert(await visible("#references li#file-hira-strabismus-20151028:target"));
        await fit();
      } else if (slug === "neuro-oph") {
        await page.selectOption("#indication", "disease:nmosd");
        await page.fill("#as-of", "2017-06-01");
        await page.check("#known");
        const fee = page.locator("#fee-c5071006-2017");
        assert.match(await fee.innerText(), /345.21점/);
        assert.match(
          await fee.locator('a[href*="apndBrdBltNo=6406"]').innerText(),
          /심평원 수가파일/,
        );
        assert.doesNotMatch(await fee.innerText(), /연결된 심의사례 없음/);
        assert.match(await page.locator("#fee-c5071-base-2017").innerText(), /313.83점/);
        await page.fill("#as-of", "2026-03-05");
        const reading = await page.locator("#reading-d8101-2026").innerText();
        assert.match(reading, /판독소견서.*경우에만 산정/);
        assert.doesNotMatch(reading, /연결된 심의사례 없음/);
      } else if (slug === "glaucoma") {
        await page.selectOption("#indication", "disease:poag");
        const registry = page.locator('#preserflo-registry .citations a').filter({ hasText: "NCT01881425" });
        assert.equal(await registry.getAttribute("href"), "https://clinicaltrials.gov/study/NCT01881425");
        await page.selectOption("#indication", "disease:ocular_hypertension");
        assert(await visible("#omidenepag-oht"));
        await page.check("#known");
        await page.fill("#as-of", "2022-06-29");
        assert(!(await visible("#dur-1154-oht")));
        await page.fill("#as-of", "2022-06-30");
        assert(await visible("#dur-1154-oht"));
        assert.match(
          await page.locator("#dur-1154-oht .citations a").innerText(),
          /식품의약품안전처 고시 제2022-49호/,
        );
        await fit();
      } else if (slug === "cataract-refractive") {
        assert.match(
          await page.locator("#cataract-same-day-consent .state").innerText(),
          /2026-03-18 선고.*2026-08-21 게시/,
        );
        assert.equal(await page.locator("#permit-withdrawal-2019006828 .citations a").count(), 1);
        const corrections = await page.locator(
          '#iol-bi0200eb-start .citations a[href*="list_no=346823"]',
        ).allTextContents();
        assert.equal(corrections.length, 2);
        for (const label of corrections) assert.match(label, /제2018-256호/);
        const claimGuide = page.locator('#lavage-preop-cataract .citations a[href*="ebook_219"]');
        assert.match(await claimGuide.innerText(), /주요청구착오유형 모음집/);
        await page.fill("#as-of", "2026-12-01");
        assert.match(await page.locator("#iol-bi0200eb .state").innerText(), /비급여 목록 \(2026-12-01 기준\)/);
        await page.fill("#as-of", "2027-01-01");
        assert(await visible("#iol-bi0200eb-2027"));
        assert(!(await visible("#iol-bi0200eb")));
        const listLabel = (n) => page.locator(
          `#cataract-iol-products-2027 .citations a[href*="apndBrdBltNo=53265"][href*="apndNo=${n}"]`,
        ).innerText();
        assert.match(await listLabel(1), /심평원 목록표/);
        assert.match(await listLabel(2), /심평원 급여중지·삭제 목록/);
        for (const id of ["illuminated-chopper-drg-2027", "illuminated-chopper-drg-codes"])
          assert.match(await page.locator(`#${id} .state`).innerText(), /선별급여 \(2027-01-01 기준\)/);
        await page.fill("#as-of", "2025-09-18");
        assert(await visible("#illuminated-chopper-criteria"));
        assert(!(await visible("#illuminated-chopper-drg")));
        await page.fill("#as-of", "2025-09-19");
        assert.match(await page.locator("#illuminated-chopper-drg .state").innerText(), /선별급여 \(2025-09-19부터\)/);
        await page.fill("#as-of", "2018-12-01");
        assert.match(await page.locator("#iol-bi0200eb-start .state").innerText(), /비급여 등재 \(2018-12-01부터\)/);
        await page.fill("#as-of", "2026-06-01");
        await page.check("#known");
        assert(await visible("#cataract-iol-2026"), "June 2026 cutoff must show 2026 IOL deduction");
        const brief2026 = await page.locator("#topic-brief").innerText();
        assert.match(brief2026, /129,300/);
        assert.doesNotMatch(brief2026, /139,400/);
        // ERG and VEP share both cataract cases, leaving room for the IOL amount.
        for (const id of ["cataract-preop-erg-2019", "cataract-preop-vep"])
          assert.equal(await page.locator("#" + id + " .cases a.warning:visible").count(), 2);
        assert.equal(await page.locator("#topic-brief .em-danger").count(), 2);
        await page.uncheck("#known");
        await page.fill("#as-of", "2027-01-01");
        const brief2027 = await page.locator("#topic-brief").innerText();
        assert.match(brief2027, /139,400/);
        assert.doesNotMatch(brief2027, /129,300/);
        await page.locator(".jump").click();
        await page.screenshot({ path: join(folder, width + "-chart.png") });
        assert.match(await page.locator("#fee-chart").innerText(), /1,037,190/);
        const base = fees.rows.filter(r => r.time_modifier === "기본" && r.copay_rate_pct === 20);
        const history = page.locator("#fee-history tbody tr");
        assert.match(await history.last().innerText(), /1,037,190[\s\S]*-103,780/);
        for (const year of [2022, 2023, 2024, 2025, 2026, 2027]) {
          const when = year + "-12-31";
          await page.fill("#as-of", when);
          const applicable = base.filter(r => r.effective_from <= when && when <= r.effective_to);
          for (const code of new Set(base.map((r) => r.code))) {
            await page.selectOption("#code", code);
            for (const day of [1, 2, 3, 4, 5, 6, 30]) {
              await page.selectOption("#days", String(day));
              const expected = applicable.filter(r => r.code === code && r.stay_days === day);
              assert.equal(expected.length, year < 2025 ? 4 : 5);
              assert.deepEqual(
                await page.locator(".values td").allTextContents(),
                expected.flatMap((r) =>
                  [r.insurer_krw, r.patient_krw, r.total_krw].map((n) =>
                    n.toLocaleString("ko-KR"),
                  ),
                ),
              );
              if (year === 2027) {
                for (const row of expected) {
                  await page.selectOption("#fee-tier", row.facility_tier);
                  const series = base.filter(r => r.code === code && r.stay_days === day && r.facility_tier === row.facility_tier)
                    .sort((a,b) => a.effective_from.localeCompare(b.effective_from));
                  assert.deepEqual(
                    await history.evaluateAll(rows => rows.map(r => [r.cells[0].innerText, r.cells[1].innerText, r.querySelector("a").getAttribute("href")])),
                    series.map(r => [r.effective_from, r.total_krw.toLocaleString("ko-KR"), artifacts[r.artifact_id].source_url]),
                  );
                }
              }
              await fit();
            }
          }
        }
        await page.selectOption("#fee-tier", "의원");
        assert(!(await visible(".difference:visible")), "A one-day estimate cannot describe a 30-day admission");
        await page.selectOption("#code", "C05100");
        await page.selectOption("#days", "1");
        await page.fill("#as-of", "2025-01-14");
        assert.match(await page.locator(".difference:visible").innerText(), /1,126,810/);
        await page.check("#known");
        assert(!(await visible("#fee-chart")));
        assert(!(await visible("#fee-history")));
        await page.fill("#as-of", "2025-01-15");
        assert(await visible("#fee-chart"));
        assert.equal(await history.count(), 4);
        await page.uncheck("#known");
        await page.fill("#as-of", "2027-01-01");
        const pointRows = "#points-chart tbody tr:visible";
        assert.match(await page.locator(pointRows).last().innerText(), /10,754\.20[\s\S]*-9\.97%/);
        for (const code of new Set(fees.points.map((r) => r.code))) {
          await page.selectOption("#points-code", code);
          for (const tier of new Set(fees.points.map((r) => r.facility_tier))) {
            await page.selectOption("#points-tier", tier);
            const series = fees.points
              .filter((r) => r.code === code && r.facility_tier === tier)
              .sort((a, b) => a.effective_from.localeCompare(b.effective_from));
            assert.deepEqual(
              await page.locator(pointRows + " td:first-of-type").allTextContents(),
              series.map((r) => Number(r.base_points).toLocaleString("ko-KR", { minimumFractionDigits: 2 })),
            );
            await fit();
          }
        }
        await page.fill("#as-of", "2026-12-31");
        assert.match(await page.locator("#fee-chart").innerText(), /1,140,970/);
        assert.doesNotMatch(await page.locator("#fee-history").innerText(), /2027-01-01/);
        assert.doesNotMatch(await page.locator("#points-chart").innerText(), /2027-01-01/);
        // Changing the date by preset must update both tables as well as the evidence cards.
        await page.locator('.preset-btn[data-preset="2027-01-01"]:visible').click();
        assert.match(await page.locator("#fee-chart").innerText(), /1,037,190/);
        assert.match(await page.locator("#points-chart").innerText(), /2027-01-01/);
        // Following a dated assertion after the charts load must move both ways in time.
        for (const [day, total] of [["2025-12-31", "1,126,810"], ["2026-01-01", "1,140,970"]]) {
          const year = day.slice(0, 4);
          const target = "#cataract-base-points-" + year;
          await page.evaluate((hash) => { location.hash = hash; }, target);
          await page.locator(target).waitFor({ state: "visible" });
          assert.equal(await page.inputValue("#as-of"), day);
          assert((await page.locator("#fee-chart").innerText()).includes(total));
          for (const id of ["#fee-history", "#points-chart"]) {
            const dates = (await page.locator(id).innerText()).match(/20\d\d-01-01/g);
            assert.equal(dates?.at(-1), year + "-01-01");
          }
        }
        await page.selectOption("#fee-rate", "7");
        assert(!(await visible(".difference:visible")));
        await page.fill("#as-of", "2026-12-01");
        assert(!(await visible("#fee-chart")));
        assert.match(await page.locator("#fee-gap").innerText(), /7%/);
        await page.selectOption("#fee-rate", "10");
        assert(!(await visible("#fee-chart")));
        // A generic missing-table message would suggest the former rate may still apply.
        const transition = page.locator("#fee-gap p:visible");
        assert.match(await transition.innerText(), /입원개시일.*10%.*7%/);
        assert.match(await transition.innerText(), /등록 상병과 관련 없는/);
        assert.equal(await transition.locator("a").getAttribute("href"), artifacts["mohw-243-copay-qa"].source_url);
        assert(!(await visible(".fee .outside")));
        await page.fill("#as-of", "2027-01-01");
        assert(await transition.isVisible());
        assert(!(await visible("#fee-chart")));
        await page.fill("#as-of", "2026-11-30");
        assert(!(await transition.isVisible()));
        assert(await visible("#fee-chart"));
        await page.selectOption("#fee-rate", "20");
        await page.selectOption("#fee-time", "야간공휴");
        await page.selectOption("#days", "30");
        await page.fill("#as-of", "2023-09-01");
        await page.check("#known");
        assert(!(await visible("#fee-lookup")));
        const night = fees.rows.filter(r => r.code === "C05100" && r.stay_days === 30 &&
          r.observed_at <= "2023-09-01" &&
          r.effective_from === "2023-01-01" && r.time_modifier === "야간공휴" && r.copay_rate_pct === 20);
        assert.equal(night.length, 3);
        assert.deepEqual(await page.locator(".values th").allTextContents(), night.map(r => r.facility_tier));
        assert.deepEqual(await page.locator("#cells li").allTextContents(), night.map(r => r.sheet_cell_locator));
        assert.match(await page.locator("#fee-gap").innerText(), /종합병원/);
        assert(!(await visible(".difference:visible")));
        await page.fill("#as-of", "2024-01-01");
        await page.selectOption("#fee-tier", "종합병원");
        assert.match(await history.last().innerText(), /2024-01-01[\s\S]*—\s*—/);
        await page.uncheck("#known");
        assert.doesNotMatch(await history.last().innerText(), /2024-01-01[\s\S]*—\s*—/);
        await page.fill("#as-of", "2023-09-01");
        assert.equal(await page.locator(".values th").count(), 4);
        assert(await visible("#fee-lookup"));
        assert.equal(await page.locator('#references a[href*="drgAmtsList.do"]').count(), 0);
        assert(!(await visible("#fee-gap p:visible")));
        assert.match(await page.locator("#fee-lookup").innerText(), /2026-12-29.*본인부담금을 뺀 값/);
        assert.match(await page.locator("#fee-lookup a").getAttribute("href"), /ipatDdcnt=30&/);
        assert.match(await page.locator(".values").nth(1).innerText(), /종합병원[\s\S]*4,563,930[\s\S]*1,274,490[\s\S]*5,838,420/);
        await page.selectOption("#days", "1");
        assert.match(await page.locator("#fee-lookup a").getAttribute("href"), /ipatDdcnt=1&/);
        assert.match(await page.locator(".values").nth(1).innerText(), /종합병원[\s\S]*299,220/);
        // Admission-day amounts and notice points have different historical coverage.
        await page.selectOption("#points-code", "C05100");
        await page.selectOption("#points-tier", "의원");
        await page.fill("#as-of", "2021-12-31");
        assert(!(await visible("#fee-chart")));
        assert.deepEqual(
          await page.locator(pointRows + " td:first-of-type").allTextContents(),
          ["12,273.89", "12,209.70"],
        );
        await page.fill("#as-of", "2019-12-31");
        assert(!(await visible("#points-chart")));
        assert(await visible("#cataract-drg-points-2019"));
      }
      if (path === "/workflows/") {
        for (const w of workflows) {
          assert(
            await visible(`.wf-list h2 a[href="/workflows/${w.workflow_id}/"]`),
            `Workflow index should link to ${w.workflow_id}`,
          );
        }
        await fit();
      } else if (path === "/workflows/indemnity-medical-consultation/") {
        const wfText = await page.locator("body").innerText();
        assert.match(wfText, /2027-03/, "Medical consultation workflow must render 2027-03 month precision");
        assert.match(wfText, /비식별|개인정보/, "Medical consultation workflow must render de-identification caveat");
        assert(
          await page.locator("tr:not([hidden]) .wf-badge-alert", { hasText: "안과 적용 제외" }).first().isVisible(),
          "KMA pilot must show unmistakable 안과 적용 제외 badge",
        );
        // Bi-temporal known_at UI check: at 2026-02-18 with #known checked, future end 2026-12-31 must be redacted.
        await page.fill("#as-of", "2026-02-18");
        await page.check("#known");
        const kmaBadgeKnown = await page.locator("#wf-consult-kma-pilot-2026-02 [data-status-badge]").innerText();
        assert.doesNotMatch(kmaBadgeKnown, /2026-12-31/, "known_at=2026-02-18 must redact future end date");
        assert.match(kmaBadgeKnown, /현행 \(2026-02-04부터\)/);
        await page.uncheck("#known");
        const kmaBadgeRetro = await page.locator("#wf-consult-kma-pilot-2026-02 [data-status-badge]").innerText();
        assert.match(kmaBadgeRetro, /2026-02-04 ~ 2026-12-31/);
        await page.fill("#as-of", "2027-01-01");
        await page.locator("a.note:visible").first().click();
        assert(await visible("#references li:target"));
        await fit();
      } else if (path === "/workflows/records-release/") {
        const recText = await page.locator("body").innerText();
        assert.match(recText, /벌금 최대 5,000,000원/, "Medical Service Act Art. 90 must display criminal 벌금");
        assert.match(recText, /벌금 최대 30,000,000원/, "Medical Service Act Art. 88 must display criminal 벌금");
        assert.doesNotMatch(recText, /과태료 최대 (5,000,000|30,000,000)원/, "Criminal fines must never display as 과태료");
        await page.locator("a.note:visible").first().click();
        assert(await visible("#references li:target"));
        await fit();
      } else if (path === "/workflows/noncovered-reporting/") {
        const ncText = await page.locator("body").innerText();
        assert.match(ncText, /과태료 최대 2,000,000원/, "Non-covered reporting fine must display administrative 과태료");
        assert(
          await page.locator("tr:not([hidden]) .wf-badge-alert", { hasText: "안과 적용 제외" }).first().isVisible(),
          "Managed benefit must show 안과 적용 제외 badge",
        );
        await page.selectOption("#tier-filter", "의원");
        assert(await visible("#wf-noncovered-clinic-cycle"));
        assert(!(await visible("#wf-noncovered-hospital-cycle")));
        await page.selectOption("#tier-filter", "");
        await page.locator("a.note:visible").first().click();
        assert(await visible("#references li:target"));
        await fit();
      } else if (path === "/workflows/claims-mechanics/") {
        const txt = await page.locator("body").innerText();
        assert.match(txt, /30일/, "Claims workflow must display 30-day patient verification appeal deadline");
        assert.match(txt, /MT031.*MT060|MT060/, "Claims workflow must display cataract DRG specific-entry codes");
        await page.locator("a.note:visible").first().click();
        assert(await visible("#references li:target"));
        await fit();
      } else if (path === "/workflows/legal-duties-consent/") {
        const txt = await page.locator("body").innerText();
        assert.match(txt, /과태료 최대 3,000,000원/, "Art. 24-2 consent fine must render as administrative 과태료");
        assert.match(txt, /2010두27639/, "Legal workflow must include arbitrary non-covered en banc ruling");
        assert.match(txt, /0\.06 이하/, "Legal workflow must include ophthalmology auto-open threshold");
        await page.locator("a.note:visible").first().click();
        assert(await visible("#references li:target"));
        await fit();
      } else if (path === "/workflows/patient-safety-kops/") {
        const txt = await page.locator("body").innerText();
        assert.match(txt, /과태료 최대 3,000,000원/, "Mandatory safety reporting fine must render as 과태료");
        assert.match(txt, /과태료 최대 1,000,000원/, "Committee/staffing fine must render as 과태료");
        await page.selectOption("#tier-filter", "의원");
        assert(await visible("#wf-safety-small-facility-exemption"));
        assert(await visible("#wf-safety-autonomous-reporting-protections"));
        assert(!(await visible("#wf-safety-mandatory-reporting-hospital")));
        await page.selectOption("#tier-filter", "상급종합");
        assert(await visible("#wf-safety-mandatory-reporting-hospital"));
        assert(await visible("#wf-safety-autonomous-reporting-protections"));
        assert(!(await visible("#wf-safety-small-facility-exemption")));
        await page.selectOption("#tier-filter", "");
        await page.locator("a.note:visible").first().click();
        assert(await visible("#references li:target"));
        await fit();
      } else if (path === "/workflows/visual-disability/") {
        const txt = await page.locator("body").innerText();
        assert.match(txt, /0\.04 이하/, "Visual disability workflow must render pension threshold 0.04");
        assert.match(txt, /730,000원|73만원/, "Visual disability workflow must render 2026 ocular prosthesis cap");
        await page.locator("a.note:visible").first().click();
        assert(await visible("#references li:target"));
        await fit();
      } else if (path.startsWith("/workflows/")) {
        const note = page.locator("a.note:visible").first();
        if (await note.count()) {
          await note.click();
          assert(await visible("#references li:target"));
        }
        await fit();
      }
      if (path.startsWith("/topics/")) {
        await page.locator(".note").first().click();
        assert(await visible("#references li:target"));
        await fit();
      }
    }
    console.log(width + "px · all routes, both themes and controls OK");
    await page.close();
  }
  assert.deepEqual(errors, []);
  const feedRes = await fetch(`http://127.0.0.1:${site.port}/feed.xml`);
  assert.equal(feedRes.status, 200);
  const feedXml = await feedRes.text();
  assert.match(feedXml, /<feed xmlns="http:\/\/www\.w3\.org\/2005\/Atom"/);
  assert.match(feedXml, /<author>[\s\S]*?<name>[^<]+<\/name>[\s\S]*?<\/author>/);
  assert.match(feedXml, /https:\/\/eyechangelog\.floaters\.dev\/changelog\/#mohw-notice-2026-222/);
  assert.match(feedXml, /https:\/\/eyechangelog\.floaters\.dev\/changelog\/#mohw-notice-2026-261/);
  for (const entry of feedXml.split("<entry>").slice(1)) {
    const id = entry.match(/<id>[^<]*#([^<]+)<\/id>/)[1];
    const event = events[id];
    if (event.event_type !== "court_ruling") continue;
    const issued = event.lifecycle_dates.issued_at;
    const published = Object.values(artifacts).filter((f) => f.event_id === id)
      .map((f) => f.published_at).sort()[0];
    assert(entry.includes(`<published>${published}T00:00:00Z</published>`), id);
    assert(entry.includes(`<updated>${event.lifecycle_dates.corrected_at ?? published}T00:00:00Z</updated>`), id);
    assert(entry.includes(issued + " 선고"), id);
    if (published !== issued) assert(entry.includes(published + " 게시"), id);
  }
  console.log("Atom /feed.xml OK");
  console.log("No console or page errors");
} finally {
  await browser.close();
  await site.stop();
}
