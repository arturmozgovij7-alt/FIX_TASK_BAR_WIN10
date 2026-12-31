#!/usr/bin/env python3
"""Об'єднує кнопки програм на панелі задач Windows 10.

Запуск:
  python fix_hotbar.py --apply       застосувати, виправити pin Firefox і перезапустити Провідник
  python fix_hotbar.py --apply --no-restart
  python fix_hotbar.py --status       показати поточні значення
  python fix_hotbar.py --restore      повернути збережені значення

Працює для поточного облікового запису Windows. Адміністраторські права
не потрібні. Перед першим застосуванням зберігає попередні значення реєстру
у %LOCALAPPDATA%\\FixHotbar, щоб їх можна було відновити.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

if os.name == "nt":
    import winreg
else:
    winreg = None  # type: ignore[assignment]


REGISTRY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
VALUE_NAMES = ("TaskbarGlomLevel", "MMTaskbarGlomLevel")
BACKUP_PATH = (
    Path(os.environ.get("LOCALAPPDATA", Path.home()))
    / "FixHotbar"
    / "taskbar_backup.json"
)
USER_START_MENU_FIREFOX = (
    Path(os.environ.get("APPDATA", Path.home()))
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Firefox.lnk"
)
COMMON_START_MENU_FIREFOX = (
    Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Firefox.lnk"
)
TASKBAR_FIREFOX_PIN = (
    Path(os.environ.get("APPDATA", Path.home()))
    / "Microsoft"
    / "Internet Explorer"
    / "Quick Launch"
    / "User Pinned"
    / "TaskBar"
    / "Firefox.lnk"
)
FIREFOX_PIN_BACKUP = BACKUP_PATH.parent / "Firefox.lnk.before_fix"
MODE_LABELS = {
    0: "об'єднувати завжди",
    1: "об'єднувати, коли панель заповнена",
    2: "ніколи не об'єднувати",
}


def require_windows() -> None:
    if os.name != "nt" or winreg is None:
        raise RuntimeError("Ця утиліта призначена для Windows 10.")


def read_registry_value(name: str) -> tuple[bool, int | None, int | None]:
    """Повертає (існує, значення, тип реєстру)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_PATH, 0, winreg.KEY_READ) as key:
            value, value_type = winreg.QueryValueEx(key, name)
            return True, value, value_type
    except FileNotFoundError:
        return False, None, None


def save_backup() -> None:
    if BACKUP_PATH.exists():
        return

    values = {}
    for name in VALUE_NAMES:
        exists, value, value_type = read_registry_value(name)
        values[name] = {"exists": exists, "value": value, "type": value_type}

    BACKUP_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = BACKUP_PATH.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps({"version": 1, "values": values}, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(BACKUP_PATH)


def apply_settings() -> None:
    save_backup()
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        REGISTRY_PATH,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        for name in VALUE_NAMES:
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 0)


def repair_firefox_pin() -> str:
    """Use Firefox's Start Menu shortcut for its taskbar pin, if both exist."""
    if not TASKBAR_FIREFOX_PIN.is_file():
        return "Firefox не знайдений серед закріплених програм; ярлик не змінювався."

    source = next(
        (
            candidate
            for candidate in (USER_START_MENU_FIREFOX, COMMON_START_MENU_FIREFOX)
            if candidate.is_file()
        ),
        None,
    )
    if source is None:
        return "Не знайдений ярлик Firefox у меню Пуск; закріплений ярлик не змінювався."

    if TASKBAR_FIREFOX_PIN.read_bytes() == source.read_bytes():
        return "Закріплений ярлик Firefox уже веде до того самого запуску, що й меню Пуск."

    FIREFOX_PIN_BACKUP.parent.mkdir(parents=True, exist_ok=True)
    if not FIREFOX_PIN_BACKUP.exists():
        shutil.copy2(TASKBAR_FIREFOX_PIN, FIREFOX_PIN_BACKUP)
    shutil.copy2(source, TASKBAR_FIREFOX_PIN)
    return "Закріплений ярлик Firefox замінено ярликом з меню Пуск; стару копію збережено."


def restore_settings() -> None:
    if not BACKUP_PATH.exists():
        raise RuntimeError(
            f"Резервної копії немає: {BACKUP_PATH}. Спочатку застосуйте --apply."
        )

    backup = json.loads(BACKUP_PATH.read_text(encoding="utf-8"))
    if backup.get("version") != 1 or not isinstance(backup.get("values"), dict):
        raise RuntimeError(f"Невідомий формат резервної копії: {BACKUP_PATH}")

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        REGISTRY_PATH,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        for name in VALUE_NAMES:
            saved = backup["values"].get(name)
            if not isinstance(saved, dict):
                raise RuntimeError(f"У резервній копії немає значення {name}.")
            if saved.get("exists"):
                winreg.SetValueEx(key, name, 0, saved["type"], saved["value"])
            else:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass

    if FIREFOX_PIN_BACKUP.exists():
        shutil.copy2(FIREFOX_PIN_BACKUP, TASKBAR_FIREFOX_PIN)
        FIREFOX_PIN_BACKUP.unlink()
    BACKUP_PATH.unlink()


def show_status() -> None:
    for name in VALUE_NAMES:
        exists, value, _ = read_registry_value(name)
        if exists:
            label = MODE_LABELS.get(value, f"невідоме значення ({value})")
            print(f"{name}: {value} — {label}")
        else:
            print(f"{name}: не задано (Windows використовує стандартне значення)")
    print(f"Резервна копія: {'є' if BACKUP_PATH.exists() else 'немає'}")


def restart_explorer() -> None:
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["taskkill.exe", "/f", "/im", "explorer.exe"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        creationflags=creation_flags,
    )
    subprocess.Popen(["explorer.exe"], creationflags=creation_flags)


def main() -> int:
    parser = argparse.ArgumentParser(description="Налаштувати об'єднання кнопок панелі задач Windows 10.")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--apply", action="store_true", help="завжди об'єднувати кнопки програм")
    action.add_argument("--restore", action="store_true", help="відновити попередні налаштування")
    action.add_argument("--status", action="store_true", help="показати поточні налаштування")
    parser.add_argument(
        "--no-restart",
        action="store_true",
        help="не перезапускати Провідник після зміни (зміна може застосуватись після виходу з облікового запису)",
    )
    args = parser.parse_args()

    try:
        require_windows()
        if args.status:
            show_status()
            return 0

        if args.apply:
            apply_settings()
            print("Увімкнено постійне об'єднання кнопок панелі задач для всіх програм і моніторів.")
            print(repair_firefox_pin())
        else:
            restore_settings()
            print("Попередні налаштування панелі задач відновлено.")

        if args.no_restart:
            print("Перезапуск пропущено. Вийдіть із Windows і зайдіть знову, щоб застосувати зміну.")
        elif args.apply:
            restart_explorer()
            print("Провідник перезапущено, щоб зміна застосувалась одразу.")
        return 0
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        print(f"Помилка: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
