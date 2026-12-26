import assert from "node:assert/strict"
import test from "node:test"
import { guideChapters, searchGuide } from "../../frontend-shared/usageGuide.mjs"

const chapter = (id, options) => guideChapters(options).find(item => item.id === id)
const text = item => JSON.stringify(item)

test("教程的相关章节都能打开，管理员内容与普通用户分开", () => {
  for (const mobile of [false, true]) {
    for (const admin of [false, true]) {
      const items = guideChapters({ admin, mobile, channels: admin })
      const ids = new Set(items.map(item => item.id))
      assert.equal(items.length, ids.size)
      assert.equal(ids.has("admin"), admin)
      assert.equal(ids.has("plan"), !admin)
      for (const item of items) {
        assert.ok(item.steps.length && item.result && item.path)
        assert.ok(item.related.every(id => ids.has(id) && item.id !== id), item.id)
        assert.doesNotMatch(text(item), /https?:\/\/|t\.me\/|@[a-z0-9_]+_bot/i)
      }
    }
  }
})

test("新建任务先授权再绑定，不能把编辑时的分发选择写成新建选项", () => {
  const intro = chapter("listen")
  assert.match(text(intro), /发布消息/)
  assert.match(text(intro), /Bot 管理 → 目标频道绑定/)
  assert.match(text(intro), /保存并监听/)
  assert.match(text(chapter("listen", { channels: true })), /频道管理 → 我的频道/)
  assert.match(text(chapter("binding")), /编辑时/)
  assert.match(text(chapter("binding")), /留空才按各频道绑定/)
  assert.doesNotMatch(text(intro), /随机选|默认 Bot|自动启动克隆/)
})

test("手机路径与按钮使用移动端的实际名称", () => {
  const mobile = { mobile: true }
  assert.match(text(chapter("listen", mobile)), /更多 → 目标频道绑定/)
  assert.match(text(chapter("listen", mobile)), /下一步.*创建/)
  assert.match(text(chapter("inbox", mobile)), /底部「账号」/)
  assert.match(text(chapter("replace", mobile)), /高级设置/)
  assert.match(text(chapter("ai", mobile)), /系统与 AI 设置 → AI 改写/)
  assert.equal(chapter("ai", mobile).page, "ai-settings")
  assert.equal(chapter("templates", mobile).page, "content-settings")
  assert.equal(chapter("templates").page, "settings")
  assert.match(text(chapter("clone", mobile)), /创建.*启动/)
  assert.match(text(chapter("choose", mobile)), /「完成后进入监听」/)
  assert.match(text(chapter("clone")), /仅保存.*保存并启动/)
})

test("按功能名、错误码、用户常用说法和正文找到对应章节", () => {
  const items = guideChapters()
  for (const [term, id] of [
    ["  二维码 ", "images"], ["403", "binding"], ["怎么绑定", "binding"], ["AI改写", "ai"],
    ["gRoK", "ai"], ["删号码", "contacts"], ["多账号", "inbox"], ["漏发", "missing"],
    ["ntfy", "push"], ["固定间隔", "schedule"], ["head footer", "templates"],
    ["采集账号", "account"], ["收不到验证码", "account"], ["Bot Token", "binding"],
    ["添加机器人", "binding"], ["绑定bot", "binding"], ["模板", "templates"], ["底部联系方式", "templates"],
    ["过滤关键词", "filter"], ["消息回复", "inbox"], ["AI回复", "reply"], ["发送失败", "missing"],
  ]) {
    assert.equal(searchGuide(items, term)[0]?.id, id, term)
  }
  assert.deepEqual(searchGuide(items, "不存在的课题999"), [])
  assert.deepEqual(searchGuide(items, "  "), items)
})

test("双端教程说明新增供应商、独立提示词、频道配文、定时附件与手机私信入口", () => {
  for (const mobile of [false, true]) {
    const guide = id => text(chapter(id, { mobile }))
    assert.match(guide("ai"), /新增供应商.*OpenAI.*频道改写.*抖音文案.*私信拟回复/)
    assert.match(guide("douyin"), /频道发布者.*下载视频.*图片输入.*原配文.*4096.*1024.*复制全文/)
    assert.match(guide("schedule"), /填入文案.*保留已有附件.*文案和视频一起填入.*不会发送/)
    assert.match(guide("reply"), /空白输入框按空格.*核对/)
  }
})

test("区分编辑、试写、队列投递和真实发送", () => {
  assert.match(text(chapter("single")), /确认发送.*立即加入队列/)
  assert.match(text(chapter("schedule")), /北京时间/)
  assert.match(text(chapter("ai")), /试写.*不会发到频道/)
  assert.ok(chapter("ai").prompt)
  assert.match(text(chapter("images")), /整张海报/)
  assert.match(text(chapter("images")), /不扫描视频/)
  assert.match(text(chapter("missing")), /未手动发过.*加入队列/)
  assert.match(text(chapter("reply")), /不会自动发/)
})
