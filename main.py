import customtkinter as ctk
import requests
import json
import os
import threading
import asyncio
import websockets
from urllib.request import urlopen

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app")

class App:
    def __init__(self, root):
        self.root = root
        self.base_url = "http://127.0.0.1:80"
        self.auth_file = os.path.join(DATA_DIR, "auth_data.json")
        self.avatar_file = os.path.join(DATA_DIR, "avatar.jpg")
        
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
        
        # Настройка темы
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        
        # Проверяем сохраненные данные
        self.load_auth_data()
        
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
        
        # Контент (пока пустой)
        content_frame = ctk.CTkFrame(self.root)
        content_frame.pack(fill="both", expand=True, padx=20, pady=20)
    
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
    root.geometry("400x380")
    app = App(root)
    root.mainloop()

if __name__ == "__main__":
    main()
