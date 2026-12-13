import os
import pandas as pd
from flask import (
    Blueprint,
    render_template,
    send_from_directory,
    current_app,
)

web = Blueprint("web", __name__)


@web.route("/")
@web.route("/index")
def index():
    """PersonalHubのアプリケーションダッシュボードを表示する。"""
    return render_template("index.html")


@web.route("/mahjong", methods=["GET", "POST"])
def mahjong():
    env_paths = [
        os.getenv("MAIN_DATA"),
        os.getenv("VERSUS_TWO"),
        os.getenv("NO_TENPAI"),
        os.getenv("DEAL_IN_RATE"),
        os.getenv("HANCHAN_EARNINGS"),
        os.getenv("RIICHI_EV"),
        os.getenv("OPEN_HAND_EV"),
    ]
    labels = [
        "main_data",
        "versus_two",
        "no_tenpai",
        "deal_in_rate",
        "hanchan_earnings",
        "riichi_ev_path",
        "open_hand_ev_path",
    ]

    send_data = {}
    for path, label in zip(env_paths, labels):
        if path:
            df = pd.read_csv(path)
            send_data[label] = df.to_dict(orient="records")
        else:
            send_data[label] = []

    return render_template("mahjong.html", data=send_data)


@web.route("/api-tool", methods=["GET"])
def api_tool():
    return render_template("api_tool/index.html")



@web.route("/react/ChatScope")
@web.route("/react/ChatScope/")
def chat_scope():
    return send_from_directory(
        os.path.join(current_app.static_folder, "react", "ChatScope"),
        "index.html",
    )


@web.route("/react/ChatScope/<path:path>")
def chat_scope_static(path):
    chatscope_dir = os.path.join(current_app.static_folder, "react", "ChatScope")
    file_path = os.path.join(chatscope_dir, path)
    if os.path.isfile(file_path):
        return send_from_directory(chatscope_dir, path)
    return send_from_directory(chatscope_dir, "index.html")

@web.route("/react/MyProgress")
@web.route("/react/MyProgress/")
def my_progress():
    return send_from_directory(
        os.path.join(
            current_app.static_folder,
            "react",
            "MyProgress",
        ),
        "index.html",
    )


@web.route("/react/MyProgress/<path:path>")
def my_progress_static(path):
    my_progress_dir = os.path.join(
        current_app.static_folder,
        "react",
        "MyProgress",
    )

    file_path = os.path.join(my_progress_dir, path)

    if os.path.isfile(file_path):
        return send_from_directory(my_progress_dir, path)

    # React Routerの画面URLを直接開いた場合はSPAのindex.htmlへ戻す
    return send_from_directory(my_progress_dir, "index.html")


@web.route("/react/MediaPlayer/")
def media_player():
    return send_from_directory(
        os.path.join(
            current_app.static_folder,
            "react",
            "MediaPlayer",
        ),
        "index.html",
    )


@web.route("/react/MediaPlayer/<path:path>")
def media_player_static(path):
    media_player_dir = os.path.join(
        current_app.static_folder,
        "react",
        "MediaPlayer",
    )

    file_path = os.path.join(media_player_dir, path)

    if os.path.isfile(file_path):
        return send_from_directory(media_player_dir, path)

    return send_from_directory(media_player_dir, "index.html")


@web.route("/react/DataManager")
@web.route("/react/DataManager/")
def data_manager():
    return send_from_directory(
        os.path.join(
            current_app.static_folder,
            "react",
            "DataManager",
        ),
        "index.html",
    )


@web.route("/react/DataManager/<path:path>")
def data_manager_static(path):
    data_manager_dir = os.path.join(
        current_app.static_folder,
        "react",
        "DataManager",
    )

    file_path = os.path.join(data_manager_dir, path)

    if os.path.isfile(file_path):
        return send_from_directory(data_manager_dir, path)

    return send_from_directory(data_manager_dir, "index.html")


# V-Portal (React SPA)
@web.route("/react/v-portal")
@web.route("/react/v-portal/")
def v_portal():
    v_portal_dir = os.path.join(
        current_app.static_folder,
        "react",
        "v-portal",
    )
    return send_from_directory(v_portal_dir, "index.html")


@web.route("/react/v-portal/<path:path>")
def v_portal_static(path):
    v_portal_dir = os.path.join(
        current_app.static_folder,
        "react",
        "v-portal",
    )

    file_path = os.path.join(v_portal_dir, path)

    if os.path.isfile(file_path):
        return send_from_directory(v_portal_dir, path)

    # React Routerの画面URLを直接開いた場合はSPAのindex.htmlへ戻す
    return send_from_directory(v_portal_dir, "index.html")


# PicShelf (React SPA)
@web.route("/react/PicShelf")
@web.route("/react/PicShelf/")
def pic_shelf():
    picshelf_dir = os.path.join(current_app.static_folder, "react", "PicShelf")
    return send_from_directory(picshelf_dir, "index.html")


@web.route("/react/PicShelf/<path:path>")
def pic_shelf_static(path):
    picshelf_dir = os.path.join(current_app.static_folder, "react", "PicShelf")
    file_path = os.path.join(picshelf_dir, path)

    if os.path.isfile(file_path):
        return send_from_directory(picshelf_dir, path)

    # React Routerなどの画面URLを直接開いた場合はSPAのindex.htmlへ戻す
    return send_from_directory(picshelf_dir, "index.html")
