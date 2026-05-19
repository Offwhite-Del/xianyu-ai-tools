"""
闲鱼自动回复 + 自动发货机器人
基于 Playwright，监控闲鱼消息，自动回复和发货

使用方法：
1. python xianyu_bot.py
2. 首次运行会打开浏览器，扫码/短信登录闲鱼
3. 登录后按 Enter 开始监控
4. 浏览器状态保存在 user_data/ 目录，下次免登录
"""

import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright

# ==================== 配置 ====================
CONFIG = {
    # 浏览器数据目录（保存登录状态）
    "user_data_dir": "./xianyu_user_data",
    # 检查消息间隔（秒），不要太频繁避免被检测
    "check_interval": 15,
    # 是否无头模式（True=后台运行）
    "headless": False,
    # 闲鱼消息页面
    "im_url": "https://www.goofish.com/im",
    # 发货文件路径
    "delivery_file": "./index.html",
    # 日志文件
    "log_file": "./bot_log.txt",
}

# ==================== 自动回复规则 ====================
# 关键词匹配 → 自动回复内容
AUTO_REPLY_RULES = [
    # [关键词列表, 回复内容]
    [
        ["在吗", "你好", "嗨", "hi", "hello", "在不在", "老板"],
        "你好！AI智能文案工作台源码，99元一份，纯原创代码。\n\n包含：AI文案生成(小红书/公众号/抖音等8大平台)、AI改写润色、AI翻译、智能摘要 + 实用工具箱（二维码/图片压缩/文本对比/字数统计）。\n\n下单后立即发源码文件，双击即用，包教包会。需要了解一下吗？"
    ],
    [
        ["怎么发货", "发货方式", "如何发货", "怎么给我"],
        "下单后我通过闲鱼聊天直接发源码文件给你。一个HTML文件，双击就能用，不需要安装任何东西。"
    ],
    [
        ["api", "key", "apikey", "密钥", "怎么用", "如何使用", "教程"],
        "AI功能需要配置API Key。推荐用DeepSeek（国内公司，注册就送500万tokens免费额度）。\n\n申请方法：\n1. 打开 platform.deepseek.com 注册\n2. 进入API Keys页面创建Key\n3. 在工具中点击设置→粘贴Key→保存\n\n5分钟搞定！工具箱功能（二维码/图片压缩等）不需要API，开箱即用。"
    ],
    [
        ["能便宜", "便宜点", "优惠", "打折", "太贵", "最低多少", "可以少"],
        "99元已经是良心价了，纯原创代码写了上千行，同类产品都卖150-200的。不过你是诚心要的话，可以给你优惠到79元，就当交个朋友。"
    ],
    [
        ["功能", "有什么功能", "能做啥", "介绍"],
        "功能清单：\n\n【AI智能写作】\n- 多平台文案生成：小红书/公众号/抖音/知乎/微博/朋友圈/产品文案/广告语\n- AI改写润色：6种模式\n- AI翻译：10+语言\n- 智能摘要\n\n【实用工具箱（免费）】\n- 二维码生成\n- 图片压缩\n- 文本差异对比\n- 字数统计\n\n支持DeepSeek/OpenAI/智谱/通义千问等\n精美深色/浅色主题切换"
    ],
    [
        ["怎么付款", "如何购买", "怎么买", "链接"],
        "直接在我闲鱼主页找到这个商品拍下就行！搜索\"AI智能文案工作台\"就能找到，或者直接去我的主页查看。"
    ],
    [
        ["源码", "代码", "能改吗", "能二次开发"],
        "源码是完整的HTML文件（约1000行），结构清晰，可以自由修改和二次开发。代码没有加密，没有混淆，没有后端依赖。"
    ],
]

# 购买后的自动发货消息
DELIVERY_MESSAGE = """感谢购买！以下是源码文件和使用说明：

【使用步骤】
1. 双击 index.html 用浏览器打开
2. 点击左下角"设置"按钮
3. API提供商选择 DeepSeek
4. 输入你的API Key，保存

【DeepSeek API Key申请（免费）】
- 打开 platform.deepseek.com 注册
- 进入API Keys页面 → 创建Key → 复制
- 注册就送500万tokens免费额度

【温馨提示】
- 工具箱功能（二维码/图片压缩等）无需API Key
- 支持切换其他模型：OpenAI/Moonshot/智谱/通义千问
- 不懂的随时问我，看到就回

如有问题截图发我，我来帮你看。"""

# 已发货记录文件
DELIVERED_FILE = "./delivered_orders.txt"


# ==================== 工具函数 ====================
def log(msg: str):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{now}] {msg}"
    print(line)
    with open(CONFIG["log_file"], "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_delivered() -> set:
    """加载已发货订单号集合"""
    if not os.path.exists(DELIVERED_FILE):
        return set()
    with open(DELIVERED_FILE, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())


def save_delivered(order_id: str):
    """记录已发货订单号"""
    with open(DELIVERED_FILE, "a", encoding="utf-8") as f:
        f.write(order_id + "\n")


def match_reply(text: str) -> str | None:
    """根据消息内容匹配自动回复"""
    text_lower = text.lower()
    for keywords, reply in AUTO_REPLY_RULES:
        for kw in keywords:
            if kw in text_lower:
                log(f"  关键词匹配: '{kw}' → 自动回复")
                return reply
    return None


# ==================== 核心逻辑 ====================
async def check_and_reply(page, delivered: set):
    """检查消息并自动回复"""
    try:
        # 刷新消息页面
        await page.goto(CONFIG["im_url"], wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)

        # 查找左侧聊天列表
        chat_items = page.locator('[class*="conversation"]')
        chat_count = await chat_items.count()

        if chat_count == 0:
            # 尝试其他选择器
            chat_items = page.locator('[class*="chat"]')
            chat_count = await chat_items.count()

        log(f"  找到 {chat_count} 个会话")

        for i in range(min(chat_count, 20)):
            try:
                item = chat_items.nth(i)
                item_text = await item.text_content()

                # 跳过没有新消息的会话（粗略判断）
                # 点击进入会话
                await item.click()
                await asyncio.sleep(2)

                # 获取最近消息
                messages = page.locator('[class*="message"]')
                msg_count = await messages.count()

                if msg_count > 0:
                    last_msg = messages.nth(msg_count - 1)
                    last_text = await last_msg.text_content()

                    # 检查是否是自己发的消息（避免重复回复）
                    # 判断是否有未读消息
                    unread = page.locator('[class*="unread"]')
                    has_unread = await unread.count() > 0

                    if has_unread and last_text:
                        log(f"  收到消息: {last_text[:80]}...")
                        reply = match_reply(last_text)

                        if reply:
                            # 找到输入框发送回复
                            input_box = page.locator('[contenteditable="true"]')
                            if await input_box.count() > 0:
                                await input_box.click()
                                await input_box.fill(reply)
                                await asyncio.sleep(0.5)
                                # 发送按钮
                                send_btn = page.locator('button:has-text("发送")')
                                if await send_btn.count() > 0:
                                    await send_btn.click()
                                    log(f"  ✅ 已自动回复")
                                else:
                                    # 尝试回车发送
                                    await input_box.press("Enter")
                                    log(f"  ✅ 已自动回复（回车发送）")

                # 返回消息列表
                await page.goto(CONFIG["im_url"], wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(1)

            except Exception as e:
                log(f"  处理会话 {i} 出错: {e}")
                continue

    except Exception as e:
        log(f"检查消息出错: {e}")


async def check_orders_and_deliver(page, delivered: set):
    """检查已付款订单并自动发货"""
    try:
        # 访问已卖出的页面
        await page.goto("https://www.goofish.com/sold", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)

        # 查找订单列表
        order_items = page.locator('[class*="order"]')
        order_count = await order_items.count()

        if order_count == 0:
            order_items = page.locator('a[href*="item"]')
            order_count = await order_items.count()

        log(f"  找到 {order_count} 个订单")

        for i in range(min(order_count, 20)):
            try:
                item = order_items.nth(i)
                item_text = await item.text_content() if await item.count() > 0 else ""

                # 检查是否已付款
                if "已付款" in item_text or "待发货" in item_text:
                    # 提取订单号
                    order_link = item.locator('a[href*="item"]')
                    if await order_link.count() > 0:
                        href = await order_link.get_attribute("href")
                        order_id = href.split("id=")[-1].split("&")[0] if "id=" in href else ""

                        if order_id and order_id not in delivered:
                            log(f"  📦 新订单待发货: {order_id}")

                            # 点击进入订单
                            await item.click()
                            await asyncio.sleep(2)

                            # 在聊天中发送文件
                            im_link = page.locator('a[href*="im"]')
                            if await im_link.count() > 0:
                                await im_link.click()
                                await asyncio.sleep(2)

                                # 发送说明文字
                                input_box = page.locator('[contenteditable="true"]')
                                if await input_box.count() > 0:
                                    await input_box.click()
                                    await input_box.fill(DELIVERY_MESSAGE)
                                    await input_box.press("Enter")
                                    await asyncio.sleep(1)
                                    log(f"  ✅ 已发送使用说明")

                                # 上传源码文件
                                file_input = page.locator('input[type="file"]')
                                if await file_input.count() > 0:
                                    abs_path = str(Path(CONFIG["delivery_file"]).resolve())
                                    await file_input.set_input_files(abs_path)
                                    await asyncio.sleep(2)
                                    log(f"  ✅ 已上传源码文件")

                                # 记录已发货
                                save_delivered(order_id)
                                delivered.add(order_id)

            except Exception as e:
                log(f"  处理订单 {i} 出错: {e}")
                continue

    except Exception as e:
        log(f"检查订单出错: {e}")


async def main():
    print("=" * 60)
    print("  闲鱼自动回复 + 自动发货机器人")
    print("=" * 60)
    print()

    delivered = load_delivered()
    log(f"启动机器人（已发货 {len(delivered)} 单）")

    async with async_playwright() as p:
        # 使用持久化浏览器上下文，保存登录状态
        user_data = Path(CONFIG["user_data_dir"]).resolve()
        user_data.mkdir(parents=True, exist_ok=True)

        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data),
            headless=CONFIG["headless"],
            viewport={"width": 1400, "height": 900},
            locale="zh-CN",
        )

        page = context.pages[0] if context.pages else await context.new_page()

        # 检查登录状态
        await page.goto("https://www.goofish.com/", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2)

        # 检查是否已登录
        login_btn = page.locator('text=登录')
        if await login_btn.count() > 0:
            print("\n⚠️  未登录！请在浏览器中扫码或短信登录闲鱼")
            print("   登录成功后按 Enter 继续...")
            input()

            # 刷新确认登录状态
            await page.goto("https://www.goofish.com/", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(2)

        log("✅ 登录状态正常，开始监控...")
        print(f"\n监控中（每 {CONFIG['check_interval']} 秒检查一次）")
        print("按 Ctrl+C 停止\n")

        check_count = 0
        try:
            while True:
                check_count += 1
                log(f"第 {check_count} 次检查")

                # 检查消息并回复
                await check_and_reply(page, delivered)

                # 检查订单并发货
                await check_orders_and_deliver(page, delivered)

                # 等待下次检查
                await asyncio.sleep(CONFIG["check_interval"])

        except KeyboardInterrupt:
            log("收到停止信号，退出...")
        finally:
            await context.close()

    log("机器人已停止")


if __name__ == "__main__":
    asyncio.run(main())
