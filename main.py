import customtkinter as ctk
import requests
import json
import os
import io
import re
import time
import queue
import threading
import asyncio
import websockets
from tkinter import filedialog
from urllib.request import urlopen

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app")

NOTIFICATION_INTERVAL = 120  # сек: окно подавления повторных уведомлений
RETRY_INTERVAL = 30  # сек: период повторных попыток упавших загрузок
THUMB_SIZE = 40  # px: размер миниатюры в списке
PERSIST_FIELDS = ('id', 'name', 'camera', 'url', 'thumb_url', 'status', 'path', 'attempts')

class App:
    def __init__(self, root):
        self.root = root
        self.base_url = "http://127.0.0.1:80"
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
        
        # UI элементы для обновления
        self.status_indicator = None
        self.status_text = None
        self.save_path_label = None
        self.downloads_frame = None
        
        # Прием файлов
        self.save_path = None
        self.downloads = []
        self.downloads_lock = threading.Lock()
        self.download_ids = set()
        self.download_queue = queue.Queue()
        self.download_worker_started = False
        self.last_notification_ts = 0.0
        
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
        
        if self.is_logged_in():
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
        if os.path.exists(self.settings_file):
            try:
                with open(self.settings_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                saved = data.get('save_path')
                if saved:
                    self.save_path = saved
            except Exception:
                pass
    
    def save_settings(self):
        data = {'save_path': self.save_path}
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
        self.ws_thread = threading.Thread(target=self.run_websocket_loop, daemon=True)
        self.ws_thread.start()
    
    def run_websocket_loop(self):
        """Запуск асинхронного цикла для вебсокета"""
        self.ws_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.ws_loop)
        self.ws_loop.run_until_complete(self.websocket_handler())
    
    async def websocket_handler(self):
        """Асинхронный обработчик вебсокета"""
        ws_url = f"ws://127.0.0.1:80/ws/app/?api_key={self.api_key}"
        print(f"Подключение к вебсокету: {ws_url}")
        
        try:
            async with websockets.connect(ws_url) as websocket:
                self.ws_connected = True
                print("Вебсокет подключен")
                # Обновляем индикатор в главном потоке
                self.root.after(0, self.update_status_indicator)
                
                # Отправляем ping для проверки соединения
                await websocket.send(json.dumps({"type": "ping"}))
                
                async for message in websocket:
                    data = json.loads(message)
                    print(f"Получено сообщение от вебсокета: {data}")
                    self.on_ws_message(data)
                    
        except Exception as e:
            print(f"Ошибка вебсокета: {e}")
            self.ws_connected = False
            # Обновляем индикатор в главном потоке
            self.root.after(0, self.update_status_indicator)
    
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
                record['status'] = 'queued'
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
        """Возобновляем все недокачанные записи после старта"""
        for record in list(self.downloads):
            if record.get('status') != 'done':
                self.download_queue.put(record)
    
    def handle_photo_added(self, data):
        """Новый файл в фотосессии: ставим в очередь загрузки"""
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
                'status': 'queued',
                'path': None,
                'attempts': 0,
            }
            self.downloads.append(record)
        
        self.download_queue.put(record)
        self.enqueue_ui(lambda: self.add_download_row(record))
        self.save_downloads()
        self.maybe_notify(name, camera)
    
    def ensure_download_worker(self):
        if not self.download_worker_started:
            self.download_worker_started = True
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
        """Периодически возвращаем упавшие загрузки в очередь до успеха"""
        while True:
            time.sleep(RETRY_INTERVAL)
            for record in list(self.downloads):
                if record.get('status') == 'error':
                    self.set_download_status(record, 'queued')
                    self.download_queue.put(record)
    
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
            response.raise_for_status()
            image = Image.open(io.BytesIO(response.content)).convert('RGB')
            image = image.resize((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
            record['thumb_image'] = image
            self.enqueue_ui(lambda: self.apply_thumbnail(record))
        except Exception as e:
            print(f"Не удалось загрузить миниатюру {record.get('name')}: {e}")
    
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
        now = time.monotonic()
        if now - self.last_notification_ts < NOTIFICATION_INTERVAL:
            return
        self.last_notification_ts = now
        sender = camera or "Камера"
        threading.Thread(
            target=self.show_notification, args=(name, sender), daemon=True
        ).start()
    
    def show_notification(self, name, sender):
        try:
            from winotify import Notification
            toast = Notification(
                app_id="ShotSync",
                title="Новый файл",
                msg=f"{name} — от {sender}",
            )
            toast.show()
        except Exception as e:
            print(f"Не удалось показать уведомление: {e}")
    
    STATUS_DISPLAY = {
        'queued': ('в очереди', 'gray'),
        'downloading': ('загрузка', '#2196F3'),
        'done': ('готово', '#4CAF50'),
        'error': ('ошибка', '#F44336'),
    }
    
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
        
        record['thumb_widget'] = thumb_label
        record['status_widget'] = status_label
        self.apply_thumbnail(record)
    
    def set_download_status(self, record, status):
        record['status'] = status
        
        def update():
            text, color = self.STATUS_DISPLAY.get(status, self.STATUS_DISPLAY['queued'])
            status_widget = record.get('status_widget')
            if status_widget is not None and status_widget.winfo_exists():
                status_widget.configure(text=text, text_color=color)
        
        self.enqueue_ui(update)
        self.save_downloads()
    
    def disconnect_websocket(self):
        """Закрытие вебсокета"""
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
        
        # Очередь загрузок
        downloads_title = ctk.CTkLabel(
            content_frame,
            text="Загрузки",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        downloads_title.pack(fill="x", pady=(0, 6))
        
        self.downloads_frame = ctk.CTkScrollableFrame(content_frame, corner_radius=10)
        self.downloads_frame.pack(fill="both", expand=True)
        
        # Восстанавливаем уже известные загрузки
        for record in self.downloads:
            self.add_download_row(record)
    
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

def main():
    root = ctk.CTk()
    root.title("ShotSync")
    root.geometry("460x620")
    app = App(root)
    root.mainloop()

if __name__ == "__main__":
    main()
