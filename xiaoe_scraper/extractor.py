"""
Course data extractor — connects to Edge or Chrome via CDP,
scroll-loads the full course catalog, and extracts video metadata.
"""
from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Callable
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.async_api import async_playwright, Page, TimeoutError as PlaywrightTimeout

from .browser import find_browser

if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class ExtractionError(RuntimeError):
    pass


def video_url(page_url: str, resource_id: str, course_id="", sub_course_id="") -> str:
    page = urlsplit(page_url)
    product = course_id or parse_qs(page.query).get("product_id", [""])[0]
    if not product:
        product = page.path.rstrip("/").split("/")[-1]
        if not product.startswith(("p_", "course_")):
            product = ""
    params = {"product_id": product} if product else {}
    if course_id:
        params["course_id"] = course_id
    if sub_course_id:
        params["sub_course_id"] = sub_course_id
    return page._replace(path=f"/p/course/video/{resource_id}", query=urlencode(params), fragment="").geturl()


class XiaoeExtractor:
    """Extract course metadata from a xiaoe-tech column page."""

    def __init__(
        self,
        course_url: str,
        password: str = "",
        cdp_url: str = "http://localhost:9222",
        headless: bool = False,
        log: Callable[[str], None] = print,
    ):
        self.course_url = course_url
        self.password = password
        self.cdp_url = cdp_url
        self.headless = headless
        self.log = log

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    async def extract(self) -> list[dict]:
        """Return a list of dicts with keys: id, name, video_url."""
        async with async_playwright() as pw:
            page = await self._connect(pw)
            try:
                await self._navigate_and_unlock(page)
                if await page.locator('.catalog_box').count() or '/p/course/ecourse/' in page.url:
                    items = await self._extract_ecourse(page)
                else:
                    await self._scroll_to_load_all(page)
                    items = await self._get_items_from_vue(page)
                if not items:
                    raise ExtractionError('未找到可下载的视频。请确认已登录、可播放，且目录包含视频小节。')
                return items
            except PlaywrightTimeout as exc:
                raise ExtractionError('页面或课程目录加载超时。请在调试浏览器中确认已登录且能打开课程目录。') from exc
            finally:
                await page.close()

    # ------------------------------------------------------------------
    # internal helpers
    # ------------------------------------------------------------------

    async def _connect(self, pw) -> Page:
        if self.headless:
            _, executable = find_browser()
            browser = await pw.chromium.launch(executable_path=executable, headless=True)
            ctx = await browser.new_context()
            return await ctx.new_page()

        browser = await pw.chromium.connect_over_cdp(self.cdp_url)
        ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
        return await ctx.new_page()

    async def _navigate_and_unlock(self, page: Page) -> None:
        self.log("正在加载课程页面…")
        await page.goto(self.course_url, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(3)

        # --- password dialog ---
        if not self.password:
            return

        # check whether password is needed
        state = await page.evaluate("""
            JSON.stringify((()=>{
                try {
                    let vm = document.getElementById('common_template_mounted_el_container').children[0].__vue__;
                    let g = vm.$store.state.goodsInfo;
                    let p = vm.$store.state.permission;
                    return {pw: g?g.have_password:0, visit: p?p.permission_visit:1};
                } catch(e) { return {error: e.message}; }
            })())
        """)
        try:
            info = json.loads(state)
            need = info.get("pw") == 1 and info.get("visit") == 0
        except Exception:
            need = False

        if not need:
            self.log("此课程无需密码")
            return

        self.log("正在输入课程密码…")
        try:
            btn = await page.query_selector("text=输入密码")
            if btn and await btn.is_visible():
                await btn.click()
                await asyncio.sleep(1)
        except Exception:
            pass

        pw = await page.query_selector("input")
        if pw and await pw.is_visible():
            await pw.fill(self.password)
            await asyncio.sleep(0.5)
            for s in ["button:has-text('确认')", "button:has-text('确定')"]:
                b = await page.query_selector(s)
                if b and await b.is_visible():
                    await b.click()
                    break
            await asyncio.sleep(3)
        self.log("课程密码已提交")

    async def _extract_ecourse(self, page: Page) -> list[dict]:
        """Expand the site's lazy-loaded chapters in catalog order."""
        await page.wait_for_selector('.catalog_box .chapter_box, .catalog_box .section_list_wrap', timeout=15000)
        catalog = page.locator('.catalog_box').first
        groups = await catalog.evaluate('''el => (el.__vue__?.subCourseArrProps || []).map(g => ({
            id: g.sub_course_id, name: g.chapter_title, count: g.section_count
        }))''')
        items = {}
        for index, group in enumerate(groups or [{'id': '', 'name': '课程目录'}]):
            if group.get('count') == 0:
                continue
            self.log(f"正在读取：{group['name']}")
            group_id = group['id']
            if group_id and await catalog.evaluate('el => el.__vue__.currentSubCourseId') != group_id:
                # The carousel hides some cards off-screen. Use the full picker.
                await catalog.locator('.select-sub-course .select-icon').evaluate('el => el.click()')
                await page.locator('.card__title-select').nth(index).evaluate('el => el.click()', timeout=5000)
                await page.wait_for_function('''id => {
                    const vm = document.querySelector('.catalog_box').__vue__;
                    return vm.currentSubCourseId === id && vm.courseCatalogList[0]?.sub_course_id === id
                        && !document.querySelector('.card__title-select');
                }''', arg=group_id, timeout=12000)

            chapters = catalog.locator('.chapter_box')
            total = await catalog.evaluate('el => el.__vue__?.catalogListTotal || 0')
            chapter_count = await chapters.count()
            if chapter_count:
                for i in range(max(total, chapter_count)):
                    if i >= await chapters.count():
                        await chapters.last.evaluate('el => el.scrollIntoView(false)')
                    chapter = chapters.nth(i)
                    expected = await chapter.evaluate('''el => {
                        const vm = el.__vue__;
                        const count = vm.chapterItem.section_num;
                        if (count && !vm.isShowSecitonsList) el.querySelector('.chapter_info').click();
                        return count;
                    }''', timeout=10000)
                    if not expected:
                        continue
                    try:
                        await page.wait_for_function('''([i, expected]) => {
                            const el = document.querySelectorAll('.catalog_box .chapter_box')[i];
                            const vm = el?.__vue__;
                            if (vm?.chapterChildren.length >= expected) return true;
                            if (vm?.chapterChildren.length && !vm.isNextPageLoading)
                                el.querySelector('.sections_list')?.scrollIntoView(false);
                            return false;
                        }''', arg=[i, expected], polling=250, timeout=15000)
                    except PlaywrightTimeout as exc:
                        raise ExtractionError(f"{group['name']} 第 {i+1} 章未加载完整（应有 {expected} 小节），请检查访问权限和网络后重试。") from exc
                    self.log(f"  {i+1}/{max(total, chapter_count)} 章：{expected} 小节")

            rows = await catalog.evaluate('''el => {
                const chapters = [...el.querySelectorAll('.chapter_box')];
                const rows = chapters.length ? chapters.flatMap(e => e.__vue__.chapterChildren)
                    : [...el.querySelectorAll('.section_list_wrap')].map(e => e.__vue__?.sectionItem);
                return rows.filter(s => s && Number(s.resource_type) === 3 && s.resource_id && s.unlock_state !== 0)
                    .map(s => ({id: s.resource_id, name: s.resource_title || s.chapter_title,
                        course: s.course_id, sub: s.sub_course_id}));
            }''')
            for row in rows:
                rid = row['id']
                items.setdefault(rid, {
                    'id': rid, 'name': row['name'] or rid,
                    'video_url': video_url(page.url, rid, row['course'], row['sub'] or group_id),
                })
            self.log(f"{group['name']}：{len(rows)} 个视频")
        return list(items.values())

    async def _scroll_to_load_all(self, page: Page) -> int:
        """Scroll until no more items load."""
        self.log("正在滚动加载课程目录…")

        # click catalog tab if present
        try:
            tab = await page.query_selector("text=目录")
            if tab:
                await tab.click()
                await asyncio.sleep(1)
        except Exception:
            pass

        prev = 0
        for i in range(15):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(1.5)
            cnt = await page.evaluate(
                "document.querySelectorAll('.content-list .list-item').length"
            )
            self.log(f"第 {i+1} 次滚动：{cnt} 条记录")
            if cnt == prev and i >= 3:
                break
            prev = cnt
        self.log(f"已加载 {cnt} 条记录")
        return cnt

    async def _get_items_from_vue(self, page: Page) -> list[dict]:
        """Read the Vue component's SingleItemList for ids + titles."""
        # resource ids
        ids_raw = await page.evaluate("""
            JSON.stringify((()=>{
                let el = document.querySelector('.content-list .list-item');
                if (!el) return [];
                let p = el.parentElement;
                while (p && !Array.isArray(p.__vue__?.SingleItemList)) p = p.parentElement;
                if (!p) return [];
                return p.__vue__.SingleItemList.map(i => ({
                    id: i.resource_id || '',
                    name: i.resource_title || ''
                }));
            })())
        """)
        items = json.loads(ids_raw)

        # clean titles via DOM (base64 to avoid encoding issues)
        titles_b64 = await page.evaluate("""
            JSON.stringify(
                Array.from(document.querySelectorAll('.content-list .list-item .content-title'))
                     .map(el => {
                         try { return btoa(unescape(encodeURIComponent(el.textContent.trim()))); }
                         catch(_) { return btoa(el.textContent.trim()); }
                     })
            )
        """)
        import base64
        b64_list = json.loads(titles_b64)
        dom_titles = [base64.b64decode(b).decode("utf-8") for b in b64_list]

        for i, item in enumerate(items):
            if i < len(dom_titles):
                item["name"] = dom_titles[i]
            item["video_url"] = video_url(page.url, item['id'])

        return items
