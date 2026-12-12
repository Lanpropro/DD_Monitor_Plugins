"""Built-in Emoji and deterministic sticker motion in project time."""
from math import pi, sin, tau

EMOJI_GROUPS = {
    '常用': '😀 😄 😂 😅 🥰 😎 🤔 😮 😭 😡 👍 👏 🙌 👀 💡 🎉 🔥 ⭐ ❤️ ✨'.split(),
    '表情': '😀 😃 😄 😁 😆 😅 😂 🤣 😊 😇 😍 🥰 😘 😋 😜 🤪 🤭 🤫 🤔 🤨 😐 🙄 😬 😏 😴 😪 😎 🤓 🥳 😮 😲 😱 🥺 😢 😭 😤 😡 🤯 🤡 💀'.split(),
    '手势': '👋 🤚 🖐️ ✋ 🖖 👌 ✌️ 🤞 🤟 🤘 🤙 👈 👉 👆 👇 ☝️ 👍 👎 ✊ 👊 👏 🙌 👐 🤲 🤝 🙏 💪 👀'.split(),
    '符号': '❤️ 💛 💚 💙 💜 🖤 💔 💕 💖 💯 💢 💥 💫 💦 💨 💤 ❗ ❓ ❌ ⭕ ✅ ⚠️ ⬆️ ⬇️ ⬅️ ➡️ 🔴 🟢'.split(),
    '物品': '🎉 🎊 🎁 🎈 🏆 🥇 🎯 🎮 🎤 🎧 🎵 🎶 🎬 📷 📺 🔔 💡 ⏰ 🚀 👑 💎 💰 🔥 ✨ ⭐ 🌙 ☀️ 🌈 🌸 🍀'.split(),
    '动物': '🐶 🐱 🐭 🐹 🐰 🦊 🐻 🐼 🐨 🐯 🦁 🐮 🐷 🐸 🐵 🙈 🙉 🙊 🐔 🐧 🐣 🦆 🦄 🐙 🐬 🐳 🐟 🐢'.split(),
    '食物': '🍎 🍊 🍋 🍌 🍉 🍇 🍓 🍒 🍑 🍍 🍅 🌽 🍞 🍔 🍟 🍕 🍜 🍣 🍙 🍿 🍦 🍰 🎂 🍪 🍫 🍭 ☕ 🍻'.split(),
}
EMOJI = list(dict.fromkeys(text for group in EMOJI_GROUPS.values() for text in group))
MOTIONS = {
    **dict.fromkeys(EMOJI, 'bounce'),
    **dict.fromkeys(EMOJI_GROUPS['符号'], 'pulse'),
    **dict.fromkeys('😂 🤣 😜 🤪 🤨 😎 🤔 😡 👀 🎉 👋 👈 👉 👆 👇 🎮 🎬 🙈 🙉 🙊'.split(), 'wiggle'),
    **dict.fromkeys('🥰 😍 😘 💡 🔥 ⭐ ✨ 🎯 🎁 👑'.split(), 'pulse'),
    **dict.fromkeys('😭 😢 😴 😪 💤 💦 🎈 💫 🎶 🌙 🌸 🦄 🐬 🚀'.split(), 'float'),
}


def sticker_pose(name, seconds):
    """Return vertical shift in sticker heights, scale and rotation."""
    if name == 'bounce':
        lift = sin(pi * (seconds % .72) / .72)**2
        return -.20*lift, 1+.05*lift, 0
    if name == 'wiggle':
        return 0, 1, 11*sin(tau*seconds/.64)
    if name == 'pulse':
        return 0, 1+.17*sin(pi*(seconds % .9)/.9)**2, 0
    if name == 'float':
        return -.12*(1-sin(tau*seconds/1.2+pi/2)), 1, 0
    return 0, 1, 0
