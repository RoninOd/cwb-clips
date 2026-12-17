#!/usr/bin/env python3
"""
Скачивает видео из постов публичного канала через MTProto (Telethon),
без ограничения t.me/s/ на ~15-20 МБ. Запускается в GitHub Actions.

Окружение: TG_API_ID, TG_API_HASH, TG_SESSION (строка из login_telethon.py).

Примеры:
  python tg_fetch.py --posts "https://t.me/news_climate25/1234 1240-1245"
  python tg_fetch.py --last 20 --max-mb 500
Посты-альбомы скачиваются целиком (все видео альбома).
Рядом с клипами пишется manifest.json: пост, дата, текст поста, файл, размер,
длительность и разрешение. Текст поста нужен для сверки фактов плашек.
"""
import argparse
import asyncio
import json
import os
import re
import sys

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import DocumentAttributeVideo

LINK = re.compile(r"(?:https?://)?t\.me/(?:s/)?([A-Za-z0-9_]{4,})/(\d+)")


def parse_posts(text: str, default_channel: str):
    """Возвращает список (канал, id). Понимает ссылки, номера и диапазоны 10-15."""
    out = []
    for tok in text.replace(",", " ").split():
        m = LINK.fullmatch(tok.strip().rstrip("/").split("?")[0])
        if m:
            out.append((m.group(1), int(m.group(2))))
        elif re.fullmatch(r"\d+", tok):
            out.append((default_channel, int(tok)))
        elif re.fullmatch(r"\d+-\d+", tok):
            a, b = map(int, tok.split("-"))
            if b < a or b - a > 200:
                sys.exit(f"Странный диапазон: {tok}")
            out += [(default_channel, i) for i in range(a, b + 1)]
        else:
            sys.exit(f"Не понимаю: {tok!r}")
    return out


def video_info(msg):
    doc = getattr(msg, "document", None)
    if not doc or not (doc.mime_type or "").startswith("video/"):
        return None
    info = {"bytes": doc.size, "mime": doc.mime_type}
    for a in doc.attributes:
        if isinstance(a, DocumentAttributeVideo):
            info.update(duration=a.duration, w=a.w, h=a.h)
    return info


async def expand_albums(client, channel, msgs):
    """Добавляет остальные части альбомов (общий grouped_id)."""
    seen = {m.id: m for m in msgs if m}
    for m in list(seen.values()):
        if m.grouped_id:
            near = await client.get_messages(channel, ids=list(range(m.id - 10, m.id + 11)))
            for n in near:
                if n and n.grouped_id == m.grouped_id:
                    seen[n.id] = n
    return [seen[k] for k in sorted(seen)]


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", default="news_climate25")
    ap.add_argument("--posts", default="")
    ap.add_argument("--last", type=int, default=0, help="последние N постов канала")
    ap.add_argument("--max-mb", type=float, default=1000, help="пропускать файлы крупнее")
    ap.add_argument("--out", default="clips")
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    client = TelegramClient(StringSession(os.environ["TG_SESSION"]),
                            int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
    await client.connect()
    if not await client.is_user_authorized():
        sys.exit("Сессия недействительна: заново запустите login_telethon.py и обновите секрет TG_SESSION")

    by_channel = {}
    for ch, i in parse_posts(a.posts, a.channel):
        by_channel.setdefault(ch, []).append(i)
    if a.last > 0:
        recent = await client.get_messages(a.channel, limit=a.last)
        by_channel.setdefault(a.channel, []).extend(m.id for m in recent)
    if not by_channel:
        sys.exit("Укажите --posts или --last")

    manifest = []
    for ch, ids in by_channel.items():
        msgs = await client.get_messages(ch, ids=sorted(set(ids)))
        msgs = await expand_albums(client, ch, msgs)
        for m in msgs:
            info = video_info(m)
            if not info:
                continue
            rec = {"channel": ch, "post": m.id, "link": f"https://t.me/{ch}/{m.id}",
                   "date_utc": m.date.isoformat(), "grouped_id": m.grouped_id,
                   "text": m.message or "", **info}
            if info["bytes"] > a.max_mb * 1024 * 1024:
                rec["skipped"] = f"больше {a.max_mb} МБ"
            else:
                name = f"{ch}_{m.id}.mp4"
                print(f"-> {name}  {info['bytes'] / 1e6:.1f} МБ", flush=True)
                await client.download_media(m, file=os.path.join(a.out, name))
                rec["file"] = name
            manifest.append(rec)

    # Подписи альбома часто стоят только на первой части: подставим её остальным.
    caps = {r["grouped_id"]: r["text"] for r in manifest if r["grouped_id"] and r["text"]}
    for r in manifest:
        if r["grouped_id"] and not r["text"]:
            r["text"] = caps.get(r["grouped_id"], "")

    with open(os.path.join(a.out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    got = sum(1 for r in manifest if "file" in r)
    print(f"Скачано видео: {got}, пропущено: {len(manifest) - got}")
    await client.disconnect()
    if got == 0:
        sys.exit("Ни одного видео не скачано")


if __name__ == "__main__":
    asyncio.run(main())
