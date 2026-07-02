import customtkinter as ctk
import requests
import json
import os
import io
import re
import sys
import time
import queue
import shutil
import threading
import asyncio
import subprocess
import websockets
import platformdirs
from tkinter import filedialog
from urllib.request import urlopen

APP_NAME = "ShotSync"


def is_frozen():
    # True when running from a PyInstaller-built .exe/.app
    return getattr(sys, "frozen", False)


def resource_path(name):
    # Path to a resource bundled into the build (or next to the source when unfrozen)
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def build_mode():
    # "portable" | "installer" -- read from a marker file bundled at build time
    try:
        with open(resource_path("build_mode.txt"), "r", encoding="utf-8") as f:
            return f.read().strip().lower()
    except Exception:
        return "installer"


def resolve_data_dir():
    # portable -> "app" next to the .exe; installer -> per-user profile dir
    if not is_frozen():
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "app")
    if build_mode() == "portable":
        return os.path.join(os.path.dirname(sys.executable), "app")
    return platformdirs.user_data_dir(APP_NAME, appauthor=False)


DATA_DIR = resolve_data_dir()
os.makedirs(DATA_DIR, exist_ok=True)

NOTIFICATION_INTERVAL = 120  # сек: окно подавления повторных уведомлений
RETRY_INTERVAL = 30  # сек: период повторных попыток упавших загрузок
DOWNLOAD_WORKERS = 4  # количество параллельных потоков загрузки
THUMB_SIZE = 40  # px: размер миниатюры в списке
PERSIST_FIELDS = ('id', 'name', 'camera', 'url', 'thumb_url', 'status', 'path', 'attempts')
IS_MAC = sys.platform == 'darwin'
IS_WINDOWS = sys.platform.startswith('win')
SOUND_CHOICES = [
    ('', 'Тишина'),
    ('notification', 'Уведомление'),
    ('gentle', 'Мягкий'),
    ('notice', 'Сигнал'),
    ('chime', 'Перезвон'),
    ('message', 'Сообщение'),
    ('icq', 'ICQ'),
]

class App:
    def __init__(self, root):
        self.root = root
        self.base_url = "https://shotsync.ru"
        self.auth_file = os.path.join(DATA_DIR, "auth_data.json")
        self.avatar_file = os.path.join(DATA_DIR, "avatar.jpg")
        self.settings_file = os.path.join(DATA_DIR, "settings.json")
        self.downloads_file = os.path.join(DATA_DIR, "downloads.json")
        
        # Данные пользователя
        self.api_key = None
        self.user_data = None
        
        # Вебсокет
        self.ws_connected = False
        self.ws_loop = None
        self.ws_thread = None
        self.ws_should_run = True
        
        # UI элементы для обновления
        self.status_indicator = None
        self.status_text = None
        self.save_path_label = None
        self.downloads_frame = None
        
        # Прием файлов
        self.save_path = None
        self.auto_save = True
        self.downloads = []
        self.downloads_lock = threading.Lock()
        self.download_ids = set()
        self.download_queue = queue.Queue()
        self.download_worker_started = False
        self.last_notification_ts = 0.0
        
        # UI: автосохранение / трей
        self.auto_save_var = None
        self.download_all_button = None
        self.tray_icon = None
        
        # Очередь UI-обновлений (Tkinter не потокобезопасен)
        self.ui_queue = queue.Queue()
        
        # Настройка темы
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        
        # Проверяем сохраненные данные
        self.load_auth_data()
        self.load_settings()
        self.load_downloads()
        self.ensure_download_worker()
        self.resume_pending_downloads()
        self.root.after(100, self.pump_ui)
        self.setup_tray()
        self.root.bind("<Unmap>", self.on_minimize)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        
        if self.is_logged_in():
            self.ensure_downloads_owner(self.user_data.get('id'))
            self.create_logged_in_ui()
            # Фоновое обновление данных профиля
            threading.Thread(target=self.refresh_user_data, daemon=True).start()
            # Подключение к вебсокету
            self.connect_websocket()
        else:
            self.create_login_ui()
    
    def is_logged_in(self):
        return self.api_key is not None and self.user_data is not None
    
    def load_auth_data(self):
        if os.path.exists(self.auth_file):
            try:
                with open(self.auth_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.api_key = data.get('api_key')
                    self.user_data = data.get('user_data')
            except:
                pass
    
    def save_auth_data(self):
        data = {
            'api_key': self.api_key,
            'user_data': self.user_data
        }
        with open(self.auth_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    
    def default_save_path(self):
        return os.path.join(os.path.expanduser("~"), "ShotSync")
    
    def load_settings(self):
        self.save_path = self.default_save_path()
        self.notification_sound = ''
        self.downloads_owner_id = None
        if os.path.exists(self.settings_file):
            try:
                with open(self.settings_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                saved = data.get('save_path')
                if saved:
                    self.save_path = saved
                if 'auto_save' in data:
                    self.auto_save = bool(data.get('auto_save'))
                if 'notification_sound' in data:
                    self.notification_sound = data.get('notification_sound', '')
                self.downloads_owner_id = data.get('downloads_owner_id')
            except Exception:
                pass
    
    def save_settings(self):
        data = {
            'save_path': self.save_path,
            'auto_save': self.auto_save,
            'notification_sound': self.notification_sound,
            'downloads_owner_id': self.downloads_owner_id,
        }
        with open(self.settings_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    
    def choose_save_path(self):
        selected = filedialog.askdirectory(
            initialdir=self.save_path or os.path.expanduser("~"),
            title="Выберите папку для сохранения файлов",
        )
        if selected:
            self.save_path = selected
            self.save_settings()
            if self.save_path_label is not None and self.save_path_label.winfo_exists():
                self.save_path_label.configure(text=self.save_path)
    
    def download_avatar(self, avatar_url):
        if not avatar_url:
            print("URL аватарки пустой")
            return False
        
        # Если URL относительный, добавляем base_url
        if avatar_url.startswith('/'):
            avatar_url = self.base_url + avatar_url
        elif not avatar_url.startswith('http'):
            print(f"Некорректный URL аватарки: {avatar_url}")
            return False
        
        try:
            print(f"Загрузка аватарки с: {avatar_url}")
            response = urlopen(avatar_url)
            with open(self.avatar_file, 'wb') as f:
                f.write(response.read())
            print("Аватарка успешно загружена")
            return True
        except Exception as e:
            print(f"Ошибка загрузки аватарки: {e}")
            return False
    
    def refresh_user_data(self):
        """Фоновое обновление данных пользователя"""
        try:
            me_url = f"{self.base_url}/api/users/me/"
            headers = {"X-Api-Key": self.api_key}
            response = requests.get(me_url, headers=headers, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                if data.get("ok"):
                    new_user_data = data.get("user")
                    
                    # Проверяем, изменились ли данные
                    old_avatar_url = self.user_data.get('avatar_url')
                    new_avatar_url = new_user_data.get('avatar_url')
                    old_display_name = self.user_data.get('display_name')
                    new_display_name = new_user_data.get('display_name')
                    
                    data_changed = (
                        old_avatar_url != new_avatar_url or
                        old_display_name != new_display_name
                    )
                    
                    if data_changed:
                        print("Данные пользователя изменились, обновляем...")
                        self.user_data = new_user_data
                        self.save_auth_data()
                        
                        # Если изменилась аватарка, скачиваем новую
                        if old_avatar_url != new_avatar_url and new_avatar_url:
                            if self.download_avatar(new_avatar_url):
                                # Обновляем UI в главном потоке
                                self.root.after(0, self.refresh_ui)
                        elif old_display_name != new_display_name:
                            # Обновляем только имя
                            self.root.after(0, self.refresh_ui)
                    else:
                        print("Данные пользователя не изменились")
        except Exception as e:
            print(f"Ошибка обновления данных пользователя: {e}")
    
    def refresh_ui(self):
        """Обновление UI после изменения данных"""
        if self.is_logged_in():
            self.clear_ui()
            self.create_logged_in_ui()
    
    def connect_websocket(self):
        """Подключение к вебсокету в отдельном потоке"""
        self.ws_should_run = True
        self.ws_thread = threading.Thread(target=self.run_websocket_loop, daemon=True)
        self.ws_thread.start()
    
    def run_websocket_loop(self):
        """Запуск асинхронного цикла для вебсокета"""
        self.ws_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.ws_loop)
        self.ws_loop.run_until_complete(self.websocket_handler())
    
    async def websocket_handler(self):
        """Асинхронный обработчик вебсокета с авто-реконнектом"""
        backoff = 3
        max_backoff = 30
        while self.ws_should_run:
            ws_url = f"wss://shotsync.ru/ws/app/?api_key={self.api_key}"
            print(f"Подключение к вебсокету: {ws_url}")
            try:
                async with websockets.connect(ws_url) as websocket:
                    self.ws_connected = True
                    backoff = 3
                    print("Вебсокет подключен")
                    self.root.after(0, self.update_status_indicator)
                    await websocket.send(json.dumps({"type": "ping"}))
                    async for message in websocket:
                        if not self.ws_should_run:
                            return
                        data = json.loads(message)
                        print(f"Получено сообщение от вебсокета: {data}")
                        self.on_ws_message(data)
            except Exception as e:
                print(f"Ошибка вебсокета: {e}")
            self.ws_connected = False
            self.root.after(0, self.update_status_indicator)
            if not self.ws_should_run:
                return
            print(f"Реконнект через {backoff}с...")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, max_backoff)
    
    def on_ws_message(self, data):
        """Обработка сообщений от вебсокета"""
        msg_type = data.get('type')
        
        if msg_type == 'connection.ready':
            print("Соединение с вебсокетом установлено")
        elif msg_type == 'pong':
            print("Pong получен")
        elif msg_type == 'camera.updated':
            camera = data.get('camera')
            print(f"Камера обновлена: {camera}")
            # TODO: Обновить UI с информацией о камере
        elif msg_type == 'shooting.updated':
            shooting = data.get('shooting')
            print(f"Съемка обновлена: {shooting}")
            # TODO: Обновить UI с информацией о съемке
        elif msg_type == 'photo.added':
            self.handle_photo_added(data)
    
    def enqueue_ui(self, fn):
        """Поставить UI-обновление в очередь главного потока"""
        self.ui_queue.put(fn)
    
    def pump_ui(self):
        """Выполнить накопленные UI-обновления в главном потоке"""
        try:
            while True:
                fn = self.ui_queue.get_nowait()
                try:
                    fn()
                except Exception as e:
                    print(f"Ошибка обновления UI: {e}")
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self.pump_ui)
    
    def load_downloads(self):
        """Загружаем сохраненную очередь, чтобы пережить перезапуск"""
        if not os.path.exists(self.downloads_file):
            return
        try:
            with open(self.downloads_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            print(f"Не удалось прочитать очередь загрузок: {e}")
            return
        for raw in data:
            record = {k: raw.get(k) for k in PERSIST_FIELDS}
            record['attempts'] = record.get('attempts') or 0
            if record.get('status') != 'done':
                record['status'] = 'pending'
            self.downloads.append(record)
            if record.get('id') is not None:
                self.download_ids.add(record['id'])
    
    def save_downloads(self):
        with self.downloads_lock:
            data = [{k: r.get(k) for k in PERSIST_FIELDS} for r in self.downloads]
        try:
            with open(self.downloads_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"Не удалось сохранить очередь загрузок: {e}")
    
    def resume_pending_downloads(self):
        """При автосохранении возобновляем недокачанные записи после старта"""
        if not self.auto_save:
            return
        for record in list(self.downloads):
            self.start_download(record)
    
    def start_download(self, record):
        """Ставим запись в очередь, если она ещё не в работе"""
        with self.downloads_lock:
            if record.get('status') in ('queued', 'downloading', 'done'):
                return
            record['status'] = 'queued'
        self.enqueue_ui(lambda: self._refresh_status_widget(record))
        self.download_queue.put(record)
        self.save_downloads()

    def _refresh_status_widget(self, record):
        """Обновить виджет статуса записи"""
        text, color = self.STATUS_DISPLAY.get(record.get('status', 'queued'), self.STATUS_DISPLAY['queued'])
        status_widget = record.get('status_widget')
        if status_widget is not None and status_widget.winfo_exists():
            status_widget.configure(text=text, text_color=color)
        self.update_download_button(record)
    
    def download_all(self):
        """Скачать все незавершённые загрузки"""
        for record in list(self.downloads):
            self.start_download(record)
    
    def handle_photo_added(self, data):
        """Новый файл в фотосессии: добавляем в список (и в очередь, если включено автосохранение)"""
        photo = data.get('photo') or {}
        photo_id = photo.get('id')
        camera = (photo.get('source_label') or '').strip()
        name = photo.get('name') or f"file_{photo_id}"
        url = photo.get('url') or photo.get('video_url') or photo.get('thumb_url')
        thumb_url = photo.get('mini_url') or photo.get('thumb_url')
        
        with self.downloads_lock:
            if photo_id is not None and photo_id in self.download_ids:
                return
            if photo_id is not None:
                self.download_ids.add(photo_id)
            record = {
                'id': photo_id,
                'name': name,
                'camera': camera,
                'url': url,
                'thumb_url': thumb_url,
                'status': 'pending',
                'path': None,
                'attempts': 0,
            }
            self.downloads.append(record)
            self._clip_downloads()
        
        self.enqueue_ui(lambda: self.add_download_row(record))
        self.enqueue_ui(self._scroll_downloads_to_bottom)
        self.save_downloads()
        self.maybe_notify(name, camera)
        if self.auto_save:
            self.start_download(record)
    
    def ensure_downloads_owner(self, user_id):
        """Очищаем загрузки, если вошёл другой пользователь"""
        if self.downloads_owner_id is not None and user_id is not None and self.downloads_owner_id != user_id:
            self.clear_all_downloads()
        self.downloads_owner_id = user_id
        self.save_settings()

    def clear_all_downloads(self):
        """Полная очистка списка загрузок"""
        with self.downloads_lock:
            removed = list(self.downloads)
            self.downloads.clear()
            self.download_ids.clear()
        for r in removed:
            self.enqueue_ui(lambda rec=r: self._destroy_row_widgets(rec))
        self.save_downloads()

    def remove_download(self, record):
        """Удалить одну запись из списка загрузок (UI + память + файл)"""
        with self.downloads_lock:
            try:
                self.downloads.remove(record)
            except ValueError:
                pass
            rid = record.get('id')
            if rid is not None:
                self.download_ids.discard(rid)
        self.enqueue_ui(lambda: self._destroy_row_widgets(record))
        self.save_downloads()

    def ensure_download_worker(self):
        if not self.download_worker_started:
            self.download_worker_started = True
            for _ in range(DOWNLOAD_WORKERS):
                threading.Thread(target=self.download_worker, daemon=True).start()
            threading.Thread(target=self.retry_loop, daemon=True).start()
    
    def download_worker(self):
        while True:
            record = self.download_queue.get()
            try:
                if record is not None:
                    self.process_download(record)
            except Exception as e:
                print(f"Сбой обработчика загрузок: {e}")
            finally:
                self.download_queue.task_done()
    
    def retry_loop(self):
        """Периодически возвращаем упавшие загрузки в очередь до успеха (только при автосохранении)"""
        while True:
            time.sleep(RETRY_INTERVAL)
            if not self.auto_save:
                continue
            for record in list(self.downloads):
                if record.get('status') == 'error':
                    self.start_download(record)
    
    def process_download(self, record):
        name = record['name']
        camera = record['camera']
        url = record.get('url')
        
        self.set_download_status(record, 'downloading')
        self.fetch_thumbnail(record)
        
        if record.get('path') and os.path.exists(record['path']):
            self.set_download_status(record, 'done')
            return
        if not url:
            print(f"Нет URL для файла {name}")
            self.set_download_status(record, 'error')
            return
        if url.startswith('/'):
            url = self.base_url + url
        
        target_dir = self.save_path or self.default_save_path()
        if camera:
            target_dir = os.path.join(target_dir, self.sanitize_name(camera))
        
        try:
            os.makedirs(target_dir, exist_ok=True)
            target_path = self.unique_path(os.path.join(target_dir, self.sanitize_name(name)))
            with requests.get(url, stream=True, timeout=60) as response:
                response.raise_for_status()
                with open(target_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
            record['path'] = target_path
            self.set_download_status(record, 'done')
            print(f"Файл сохранен: {target_path}")
        except Exception as e:
            record['attempts'] = record.get('attempts', 0) + 1
            self.set_download_status(record, 'error')
            print(f"Ошибка загрузки файла {name} (попытка {record['attempts']}): {e}")
    
    def fetch_thumbnail(self, record):
        """Скачиваем миниатюру для отображения в списке"""
        url = record.get('thumb_url')
        if not url or record.get('thumb_image') is not None:
            return
        if url.startswith('/'):
            url = self.base_url + url
        try:
            from PIL import Image
            response = requests.get(url, timeout=20)
            if response.status_code == 404:
                self.remove_download(record)
                return
            response.raise_for_status()
            image = Image.open(io.BytesIO(response.content)).convert('RGB')
            # Crop to center square preserving aspect ratio
            w, h = image.size
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            image = image.crop((left, top, left + side, top + side))
            image = image.resize((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
            record['thumb_image'] = image
            self.enqueue_ui(lambda: self.apply_thumbnail(record))
        except Exception as e:
            print(f"Не удалось загрузить миниатюру {record.get('name')}: {e}")
        finally:
            record['thumb_fetching'] = False
    
    def apply_thumbnail(self, record):
        widget = record.get('thumb_widget')
        image = record.get('thumb_image')
        if widget is None or not widget.winfo_exists() or image is None:
            return
        ctk_image = ctk.CTkImage(image, size=(THUMB_SIZE, THUMB_SIZE))
        record['thumb_ctk'] = ctk_image
        widget.configure(image=ctk_image, text="")
    
    @staticmethod
    def sanitize_name(value):
        cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value)).strip().strip('.')
        return cleaned or 'file'
    
    @staticmethod
    def unique_path(path):
        if not os.path.exists(path):
            return path
        base, ext = os.path.splitext(path)
        index = 1
        while True:
            candidate = f"{base} ({index}){ext}"
            if not os.path.exists(candidate):
                return candidate
            index += 1
    
    def maybe_notify(self, name, camera):
        """Системное уведомление с подавлением частых повторов"""
        self.play_notification_sound()
        now = time.monotonic()
        if now - self.last_notification_ts < NOTIFICATION_INTERVAL:
            return
        self.last_notification_ts = now
        sender = camera or "Камера"
        threading.Thread(
            target=self.show_notification, args=(name, sender), daemon=True
        ).start()
    
    def play_notification_sound(self):
        """Воспроизводим выбранный звук уведомления"""
        sound_name = self.notification_sound
        if not sound_name:
            return
        sound_file = self.find_sound_file(sound_name)
        if not sound_file:
            return
        threading.Thread(target=self._play_sound, args=(sound_file,), daemon=True).start()
    
    @staticmethod
    def find_sound_file(name):
        """Ищем файл звука рядом с исполняемым файлом или в исходниках"""
        filename = f"{name}.ogg"
        candidates = [
            resource_path(os.path.join("sounds", filename)),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "app", "sounds", filename),
        ]
        for path in candidates:
            if os.path.exists(path):
                return path
        return None
    
    @staticmethod
    def _play_sound(path):
        """Кроссплатформенное воспроизведение OGG-файла"""
        try:
            if IS_WINDOWS:
                # Windows: use PowerShell + MediaPlayer
                ps_cmd = (
                    f'Add-Type -AssemblyName PresentationCore;'
                    f'$p=New-Object System.Windows.Media.MediaPlayer;'
                    f'$p.Open([Uri]::new("{path}"));'
                    f'$p.Play();Start-Sleep -Milliseconds 3000'
                )
                subprocess.run(["powershell", "-Command", ps_cmd], check=False,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            elif IS_MAC:
                subprocess.run(["afplay", path], check=False)
            else:
                # Linux: try paplay (PulseAudio), then aplay, then ffplay
                for cmd in (["paplay", path], ["ogg123", path], ["ffplay", "-nodisp", "-autoexit", path]):
                    if shutil.which(cmd[0]):
                        subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        break
        except Exception as e:
            print(f"Ошибка воспроизведения звука: {e}")
    
    def show_notification(self, name, sender):
        title = "Новый файл"
        message = f"{name} — от {sender}"
        icon_path = find_icon("png") or find_icon("ico")
        try:
            if IS_WINDOWS:
                from winotify import Notification
                kwargs = {"app_id": "ShotSync", "title": title, "msg": message}
                if icon_path:
                    kwargs["icon"] = os.path.abspath(icon_path)
                Notification(**kwargs).show()
            elif IS_MAC:
                script = f'display notification {json.dumps(message)} with title {json.dumps(title)}'
                subprocess.run(["osascript", "-e", script], check=False)
            elif shutil.which("notify-send"):
                cmd = ["notify-send"]
                if icon_path:
                    cmd += ["-i", icon_path]
                cmd += [title, message]
                subprocess.run(cmd, check=False)
            else:
                print(f"{title}: {message}")
        except Exception as e:
            print(f"Не удалось показать уведомление: {e}")
    
    STATUS_DISPLAY = {
        'pending': ('ожидает', 'gray'),
        'queued': ('в очереди', 'gray'),
        'downloading': ('загрузка', '#2196F3'),
        'done': ('готово', '#4CAF50'),
        'error': ('ошибка', '#F44336'),
    }
    
    MAX_VISIBLE_DOWNLOADS = 50

    def _clip_downloads(self):
        """Keep only the last MAX_VISIBLE_DOWNLOADS items in memory and UI"""
        overflow = len(self.downloads) - self.MAX_VISIBLE_DOWNLOADS
        if overflow <= 0:
            return
        removed = self.downloads[:overflow]
        del self.downloads[:overflow]
        for r in removed:
            rid = r.get('id')
            if rid is not None:
                self.download_ids.discard(rid)
            self.enqueue_ui(lambda rec=r: self._destroy_row_widgets(rec))

    @staticmethod
    def _destroy_row_widgets(record):
        for key in ('thumb_widget', 'status_widget', 'download_button'):
            w = record.get(key)
            if w is not None:
                try:
                    parent = w.master
                    if parent is not None and parent.winfo_exists():
                        parent.destroy()
                        break
                except Exception:
                    pass

    def _scroll_downloads_to_bottom(self):
        """Scroll the downloads list to the bottom"""
        if self.downloads_frame is None or not self.downloads_frame.winfo_exists():
            return
        self.downloads_frame._parent_canvas.yview_moveto(1.0)

    def add_download_row(self, record):
        if self.downloads_frame is None or not self.downloads_frame.winfo_exists():
            return
        text, color = self.STATUS_DISPLAY.get(record['status'], self.STATUS_DISPLAY['queued'])
        
        row = ctk.CTkFrame(self.downloads_frame, corner_radius=4)
        row.pack(fill="x", padx=3, pady=1)
        
        thumb_label = ctk.CTkLabel(
            row, text="", width=THUMB_SIZE, height=THUMB_SIZE, fg_color="#2b2b2b", corner_radius=3
        )
        thumb_label.pack(side="left", padx=(4, 6), pady=3)
        
        info = ctk.CTkFrame(row, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)
        
        name_label = ctk.CTkLabel(info, text=record['name'], font=ctk.CTkFont(size=11, weight="bold"), anchor="w")
        name_label.pack(fill="x")
        
        sub_label = ctk.CTkLabel(
            info,
            text=record['camera'] or "Без камеры",
            font=ctk.CTkFont(size=9),
            text_color="gray",
            anchor="w",
        )
        sub_label.pack(fill="x")
        
        status_label = ctk.CTkLabel(row, text=text, font=ctk.CTkFont(size=9), text_color=color)
        status_label.pack(side="right", padx=8)
        
        download_button = ctk.CTkButton(
            row, text="Скачать", width=64, height=24, font=ctk.CTkFont(size=10),
            command=lambda r=record: self.start_download(r),
        )
        
        record['thumb_widget'] = thumb_label
        record['status_widget'] = status_label
        record['download_button'] = download_button
        self.apply_thumbnail(record)
        self.update_download_button(record)
        self.ensure_thumbnail(record)
    
    def ensure_thumbnail(self, record):
        """Подгружаем превью в фоне, чтобы оно было видно даже до скачивания файла"""
        if not record.get('thumb_url') or record.get('thumb_image') is not None or record.get('thumb_fetching'):
            return
        record['thumb_fetching'] = True
        threading.Thread(target=self.fetch_thumbnail, args=(record,), daemon=True).start()
    
    def update_download_button(self, record):
        """Кнопка «Скачать» видна, когда автосохранение выключено и файл ещё не скачан"""
        button = record.get('download_button')
        if button is None or not button.winfo_exists():
            return
        show = (not self.auto_save) and record.get('status') in ('pending', 'error')
        if show and not button.winfo_ismapped():
            button.pack(side="right", padx=(0, 4))
        elif not show and button.winfo_ismapped():
            button.pack_forget()
    
    def set_download_status(self, record, status):
        record['status'] = status
        
        def update():
            text, color = self.STATUS_DISPLAY.get(status, self.STATUS_DISPLAY['queued'])
            status_widget = record.get('status_widget')
            if status_widget is not None and status_widget.winfo_exists():
                status_widget.configure(text=text, text_color=color)
            self.update_download_button(record)
        
        self.enqueue_ui(update)
        self.save_downloads()
    
    def toggle_auto_save(self):
        if self.auto_save_var is not None:
            self.auto_save = bool(self.auto_save_var.get())
        self.save_settings()
        self.update_download_all_button()
        for record in list(self.downloads):
            self.update_download_button(record)
        if self.auto_save:
            for record in list(self.downloads):
                self.start_download(record)
    
    def on_sound_changed(self, label):
        """Обработчик выбора звука из выпадающего списка"""
        label_to_value = {lbl: val for val, lbl in SOUND_CHOICES}
        self.notification_sound = label_to_value.get(label, '')
        self.save_settings()
        self.play_notification_sound()
    
    def update_download_all_button(self):
        button = self.download_all_button
        if button is None or not button.winfo_exists():
            return
        if not self.auto_save and not button.winfo_ismapped():
            button.pack(side="right")
        elif self.auto_save and button.winfo_ismapped():
            button.pack_forget()
    
    def tray_image(self):
        from PIL import Image, ImageDraw
        icon_png = find_icon("png")
        if icon_png:
            try:
                return Image.open(icon_png).convert('RGBA').resize((64, 64))
            except Exception:
                pass
        image = Image.new('RGB', (64, 64), '#1f6aa5')
        ImageDraw.Draw(image).text((24, 20), "S", fill='white')
        return image
    
    def setup_tray(self):
        """Иконка в системном трее (Windows) / меню-баре (macOS)"""
        try:
            import pystray
            menu = pystray.Menu(
                pystray.MenuItem("Открыть", self.on_tray_open, default=True),
                pystray.MenuItem("Выход", self.on_tray_quit),
            )
            self.tray_icon = pystray.Icon("ShotSync", self.tray_image(), "ShotSync", menu)
            # Демон-поток с run() — самый надёжный способ на всех ОС
            threading.Thread(target=self.tray_icon.run, daemon=True).start()
        except Exception as e:
            print(f"Системный трей недоступен: {e}")
            self.tray_icon = None
    
    def on_minimize(self, event):
        """При сворачивании прячем окно в трей"""
        if event.widget is not self.root or self.tray_icon is None:
            return
        try:
            if self.root.state() == 'iconic':
                self.root.after(10, self.root.withdraw)
        except Exception:
            pass
    
    def on_close(self):
        # Крестик: гасим иконку трея и выходим
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
        self.root.destroy()
    
    def on_tray_open(self, icon=None, item=None):
        self.root.after(0, self.restore_window)
    
    def restore_window(self):
        self.root.deiconify()
        try:
            self.root.state('normal')
        except Exception:
            pass
        self.root.lift()
        self.root.focus_force()
    
    def on_tray_quit(self, icon=None, item=None):
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
        self.root.after(0, self.root.destroy)
    
    def disconnect_websocket(self):
        """Закрытие вебсокета"""
        self.ws_should_run = False
        self.ws_connected = False
        self.update_status_indicator()
        if self.ws_loop:
            self.ws_loop.call_soon_threadsafe(self.ws_loop.stop)
    
    def update_status_indicator(self):
        """Обновление индикатора статуса"""
        if self.status_indicator and self.status_text:
            if self.ws_connected:
                self.status_indicator.configure(text_color="#4CAF50")  # Зеленый
                self.status_text.configure(text="онлайн", text_color="#4CAF50")
            else:
                self.status_indicator.configure(text_color="gray")
                self.status_text.configure(text="офлайн", text_color="gray")
    
    def create_login_ui(self):
        # Заголовок
        title_label = ctk.CTkLabel(
            self.root, 
            text="ShotSync", 
            font=ctk.CTkFont(size=28, weight="bold")
        )
        title_label.pack(pady=(20, 10))
        
        subtitle_label = ctk.CTkLabel(
            self.root,
            text="Войдите в свой аккаунт",
            font=ctk.CTkFont(size=12)
        )
        subtitle_label.pack(pady=(0, 15))
        
        # Фрейм для формы
        login_frame = ctk.CTkFrame(self.root, corner_radius=10)
        login_frame.pack(fill="x", padx=30, pady=5)
        
        # Метка логина
        username_label = ctk.CTkLabel(
            login_frame,
            text="Логин:",
            font=ctk.CTkFont(size=11)
        )
        username_label.pack(anchor="w", pady=(15, 3), padx=15)
        
        # Поле логина
        self.username_entry = ctk.CTkEntry(
            login_frame,
            placeholder_text="Введите логин",
            height=35,
            font=ctk.CTkFont(size=13),
            border_color="gray"
        )
        self.username_entry.pack(fill="x", pady=(0, 10), padx=15)
        self.username_entry.bind('<Return>', lambda e: self.on_login())
        
        # Метка пароля
        password_label = ctk.CTkLabel(
            login_frame,
            text="Пароль:",
            font=ctk.CTkFont(size=11)
        )
        password_label.pack(anchor="w", pady=(0, 3), padx=15)
        
        # Поле пароля
        self.password_entry = ctk.CTkEntry(
            login_frame,
            placeholder_text="Введите пароль",
            show="*",
            height=35,
            font=ctk.CTkFont(size=13),
            border_color="gray"
        )
        self.password_entry.pack(fill="x", pady=(0, 15), padx=15)
        self.password_entry.bind('<Return>', lambda e: self.on_login())
        
        # Кнопка входа
        login_button = ctk.CTkButton(
            login_frame,
            text="Войти",
            command=self.on_login,
            height=38,
            font=ctk.CTkFont(size=14, weight="bold")
        )
        login_button.pack(fill="x", pady=(0, 15), padx=15)
        
        # Метка для сообщений
        self.status_label = ctk.CTkLabel(
            self.root,
            text="",
            font=ctk.CTkFont(size=12),
            text_color="gray"
        )
        self.status_label.pack(pady=10)
        
        # Фокус на поле логина
        self.username_entry.focus()
    
    def clear_ui(self):
        for widget in self.root.winfo_children():
            widget.destroy()
    
    def create_logged_in_ui(self):
        # Верхняя панель
        header_frame = ctk.CTkFrame(self.root, height=60)
        header_frame.pack(fill="x", padx=0, pady=0)
        
        # Аватарка
        if os.path.exists(self.avatar_file):
            from PIL import Image, ImageDraw
            image = Image.open(self.avatar_file)
            image = image.resize((32, 32), Image.Resampling.LANCZOS)
            
            # Создаем круглую маску
            mask = Image.new('L', (32, 32), 0)
            draw = ImageDraw.Draw(mask)
            draw.ellipse((0, 0, 32, 32), fill=255)
            
            # Применяем маску к изображению
            image.putalpha(mask)
            
            ctk_image = ctk.CTkImage(image, size=(32, 32))
            avatar_label = ctk.CTkLabel(header_frame, image=ctk_image, text="", width=32, height=32)
            avatar_label.pack(side="left", padx=15, pady=10)
        else:
            # Заглушка для аватарки
            avatar_label = ctk.CTkLabel(
                header_frame,
                text=self.user_data.get('display_name', 'U')[0].upper(),
                font=ctk.CTkFont(size=16, weight="bold"),
                width=32,
                height=32,
                corner_radius=16
            )
            avatar_label.pack(side="left", padx=15, pady=10)
        
        # Контейнер для имени и статуса (справа от аватарки)
        user_info_frame = ctk.CTkFrame(header_frame, fg_color="transparent")
        user_info_frame.pack(side="left", padx=5)
        
        # Имя пользователя (уменьшенный шрифт)
        name_label = ctk.CTkLabel(
            user_info_frame,
            text=self.user_data.get('display_name', 'Пользователь'),
            font=ctk.CTkFont(size=14, weight="bold")
        )
        name_label.pack(side="top", anchor="w", pady=(10, 0))
        
        # Индикатор статуса
        status_frame = ctk.CTkFrame(user_info_frame, fg_color="transparent")
        status_frame.pack(side="top", anchor="w")
        
        # Цветной кружок
        self.status_indicator = ctk.CTkLabel(
            status_frame,
            text="●",
            font=ctk.CTkFont(size=10),
            text_color="gray"  # Начальный цвет - офлайн
        )
        self.status_indicator.pack(side="left")
        
        # Текст статуса
        self.status_text = ctk.CTkLabel(
            status_frame,
            text="офлайн",
            font=ctk.CTkFont(size=10),
            text_color="gray"
        )
        self.status_text.pack(side="left", padx=2)
        
        # Обновляем индикатор
        self.update_status_indicator()
        
        # Кнопка выхода
        logout_button = ctk.CTkButton(
            header_frame,
            text="Выйти",
            command=self.on_logout,
            height=30,
            width=80,
            font=ctk.CTkFont(size=12)
        )
        logout_button.pack(side="right", padx=15, pady=10)
        
        # Контент
        content_frame = ctk.CTkFrame(self.root, fg_color="transparent")
        content_frame.pack(fill="both", expand=True, padx=15, pady=15)
        
        # Настройки: папка сохранения
        settings_frame = ctk.CTkFrame(content_frame, corner_radius=10)
        settings_frame.pack(fill="x", pady=(0, 12))
        
        settings_title = ctk.CTkLabel(
            settings_frame,
            text="Папка сохранения",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        settings_title.pack(fill="x", padx=12, pady=(10, 4))
        
        path_row = ctk.CTkFrame(settings_frame, fg_color="transparent")
        path_row.pack(fill="x", padx=12, pady=(0, 12))
        
        self.save_path_label = ctk.CTkLabel(
            path_row,
            text=self.save_path or self.default_save_path(),
            font=ctk.CTkFont(size=11),
            text_color="gray",
            anchor="w",
        )
        self.save_path_label.pack(side="left", fill="x", expand=True)
        
        choose_button = ctk.CTkButton(
            path_row,
            text="Выбрать…",
            command=self.choose_save_path,
            width=90,
            height=30,
            font=ctk.CTkFont(size=12),
        )
        choose_button.pack(side="right", padx=(8, 0))
        
        # Автосохранение + звук в одном ряду
        options_row = ctk.CTkFrame(settings_frame, fg_color="transparent")
        options_row.pack(fill="x", padx=12, pady=(0, 12))
        
        self.auto_save_var = ctk.BooleanVar(value=self.auto_save)
        auto_save_checkbox = ctk.CTkCheckBox(
            options_row,
            text="Автосохранение",
            variable=self.auto_save_var,
            command=self.toggle_auto_save,
            font=ctk.CTkFont(size=12),
            checkbox_width=18,
            checkbox_height=18,
        )
        auto_save_checkbox.pack(side="left")
        
        sound_frame = ctk.CTkFrame(options_row, fg_color="transparent")
        sound_frame.pack(side="right")
        
        sound_label = ctk.CTkLabel(
            sound_frame,
            text="Звук:",
            font=ctk.CTkFont(size=11),
        )
        sound_label.pack(side="left", padx=(0, 6))
        
        sound_labels = [label for _, label in SOUND_CHOICES]
        current_label = dict(SOUND_CHOICES).get(self.notification_sound, 'Тишина')
        self.sound_var = ctk.StringVar(value=current_label)
        sound_dropdown = ctk.CTkOptionMenu(
            sound_frame,
            variable=self.sound_var,
            values=sound_labels,
            command=self.on_sound_changed,
            font=ctk.CTkFont(size=11),
            width=150,
            height=28,
        )
        sound_dropdown.pack(side="left")
        
        # Очередь загрузок
        downloads_header = ctk.CTkFrame(content_frame, fg_color="transparent")
        downloads_header.pack(fill="x", pady=(0, 6))
        
        downloads_title = ctk.CTkLabel(
            downloads_header,
            text="Загрузки",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        downloads_title.pack(side="left")
        
        self.download_all_button = ctk.CTkButton(
            downloads_header,
            text="Скачать все",
            command=self.download_all,
            width=100,
            height=26,
            font=ctk.CTkFont(size=11),
        )
        
        self.downloads_frame = ctk.CTkScrollableFrame(content_frame, corner_radius=10)
        self.downloads_frame.pack(fill="both", expand=True)
        
        # Восстанавливаем уже известные загрузки
        for record in self.downloads:
            self.add_download_row(record)
        self.update_download_all_button()
    
    def on_logout(self):
        # Отключаем вебсокет
        self.disconnect_websocket()
        
        # Удаляем сохраненные данные
        if os.path.exists(self.auth_file):
            os.remove(self.auth_file)
        if os.path.exists(self.avatar_file):
            os.remove(self.avatar_file)
        
        self.api_key = None
        self.user_data = None
        
        # Переключаем UI на форму входа
        self.clear_ui()
        self.create_login_ui()
    
    def on_login(self):
        username = self.username_entry.get()
        password = self.password_entry.get()
        
        if not username or not password:
            self.status_label.configure(text="Введите логин и пароль", text_color="red")
            return
        
        self.status_label.configure(text="Вход...", text_color="gray")
        
        try:
            login_url = f"{self.base_url}/api/users/login/"
            response = requests.post(
                login_url,
                json={"login": username, "password": password},
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get("ok"):
                    self.api_key = data.get("key")
                    self.user_data = data.get("user")
                    print(f"Получены данные пользователя: {self.user_data}")
                    
                    # Скачиваем аватарку
                    avatar_url = self.user_data.get('avatar_url')
                    print(f"URL аватарки из API: {avatar_url}")
                    if avatar_url:
                        self.download_avatar(avatar_url)
                    
                    # Сохраняем данные
                    self.save_auth_data()
                    
                    # Очищаем загрузки если сменился пользователь
                    self.ensure_downloads_owner(self.user_data.get('id'))
                    
                    # Переключаем UI
                    self.clear_ui()
                    self.create_logged_in_ui()
                    
                    # Подключаем вебсокет
                    self.connect_websocket()
                else:
                    self.status_label.configure(
                        text=data.get("message", "Ошибка входа"), 
                        text_color="red"
                    )
            else:
                self.status_label.configure(
                    text=f"Ошибка: {response.status_code}", 
                    text_color="red"
                )
        except requests.exceptions.RequestException as e:
            self.status_label.configure(
                text=f"Ошибка соединения: {str(e)}", 
                text_color="red"
            )

def find_icon(ext):
    # Look for a bundled icon (build root) or the source tree copy
    for path in (resource_path(f"icon.{ext}"),
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), "packaging", "icons", f"icon.{ext}")):
        if os.path.exists(path):
            return path
    return None


def set_window_icon(root):
    try:
        if IS_WINDOWS:
            ico = find_icon("ico")
            if ico:
                root.iconbitmap(ico)
        else:
            png = find_icon("png")
            if png:
                from PIL import Image, ImageTk
                root.iconphoto(True, ImageTk.PhotoImage(Image.open(png)))
    except Exception as e:
        print(f"Не удалось установить иконку окна: {e}")


def main():
    root = ctk.CTk()
    root.title("ShotSync")
    root.geometry("460x620")
    set_window_icon(root)
    app = App(root)
    root.mainloop()

if __name__ == "__main__":
    main()
