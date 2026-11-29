import os
import locale
from flask import (
    Blueprint,
    render_template,
    request,
    make_response,
    Response,
    jsonify,
    send_from_directory,
    current_app,
)
import pandas as pd

from app.models import db, VideoDataModel
from app.media.media_paths import get_video_directories, get_audio_directories

web = Blueprint("web", __name__)


@web.route("/watchVideo", methods=["GET", "POST"])
def watch_video() -> Response:
    if request.method == "GET":
        v_param = request.args.get("v")
        time_param = request.args.get("t")
        mode_param = request.args.get("mode")

        locale.setlocale(locale.LC_COLLATE, "ja_JP.UTF-8")
        videos = db.session.query(VideoDataModel).order_by(VideoDataModel.path).all()
        videos.sort(
            key=lambda v: (
                os.path.normpath(os.path.dirname(v.path)),
                locale.strxfrm(v.original_name),
            )
        )

        video_data = [
            {
                "dirpath": os.path.dirname(item.path)[
                    os.path.dirname(item.path).index("static") :
                ],
                "filename": item.new_name,
                "filetitle": item.original_name,
            }
            for item in videos
        ]

        send_data = {
            "items": video_data,
            "settings": {
                "v": v_param or "",
                "t": time_param or 0,
                "mode": mode_param or "loop",
            },
        }

        response = make_response(
            render_template("watchVideo.html", data=send_data)
        )
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Expires"] = 0
        response.headers["Pragma"] = "no-cache"
        return response

    return jsonify({"error": "Unsupported method"}), 405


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

// V-Portal (React SPA)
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

