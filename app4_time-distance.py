import numpy as np  # type: ignore
import streamlit as st  # type: ignore
import pandas as pd  # type: ignore
from PIL import Image  # type: ignore
import datetime
import matplotlib.pyplot as plt  # type: ignore
from matplotlib.colors import ListedColormap  # type: ignore
import urllib.parse
import requests as http_requests  # type: ignore
import json
import yaml  # type: ignore
from pathlib import Path
# Patch streamlit-drawable-canvas for Streamlit 1.56+ compatibility.
# The package calls st.elements.image.image_to_url(image, width, ...) which moved
# to st.elements.lib.image_utils and changed its signature (width → LayoutConfig).
import os as _os
import streamlit.elements.image as _st_image  # type: ignore
from streamlit.elements.lib.image_utils import image_to_url as _new_image_to_url  # type: ignore
from streamlit.elements.lib.layout_utils import LayoutConfig as _LayoutConfig  # type: ignore

# Patch streamlit-drawable-canvas for Streamlit 1.56+ and Cloud compatibility.
# 1) image_to_url moved to st.elements.lib.image_utils with a new signature
# 2) On Cloud, the canvas component prefixes only the origin to media URLs,
#    missing the /~/+/ path prefix that Cloud requires.
def _compat_image_to_url(image, width, clamp, channels, output_format, image_id):
    url = _new_image_to_url(image, _LayoutConfig(width=width), clamp, channels, output_format, image_id)
    if _os.environ.get("STREAMLIT_SHARING_MODE") or _os.path.exists("/mount/src"):
        url = "/~/+/" + url.lstrip("/")
    return url

_st_image.image_to_url = _compat_image_to_url

from streamlit_drawable_canvas import st_canvas  # type: ignore

# =========================================================
# -------------------- CONFIGURATION ----------------------
# =========================================================
st.set_page_config(page_title = "Solar Jet Velocity Estimator", page_icon="Documentation/icon.ico", layout = "wide")

with Path('Config/config_project.yaml').open('r') as file:
    config = yaml.safe_load(file)

with Path('Config/config_documentation.yaml').open('r') as file:
    documentation = yaml.safe_load(file)

with Path('db/aia304_cmap.json').open('r') as file:
    colors = np.array(json.load(file))
    cmap_aia = ListedColormap(colors)

cmap_grey = plt.get_cmap("Greys")  # type: ignore
st.set_page_config(layout="wide")

# =========================================================
# -------------------- FUNCTIONS --------------------------
# =========================================================

# --------- FUNCTIONS TO DISPLAY MEDIA --------------------

def get_norm_canvas_image_linear(z, vmin, vmax, cmap=cmap_aia):
    flipped_z = np.flipud(z)
    # Clip + normalize based on sliders
    z_clipped = np.clip(flipped_z, vmin, vmax)
    z_norm = (z_clipped - vmin) / (vmax - vmin)
    # color map
    rgba = cmap(z_norm)   # shape: (ny, nx, 4)
    # Convert to image
    rgb = (rgba[:, :, :3] * 255).astype(np.uint8)  # drop alpha # type: ignore
    # Create image
    image = Image.fromarray(rgb)
    return image


def display_documentation_image(documentation, key):
    try:
        img_cfg = documentation["documentation_media"]["media_files"][key]
        base_path = documentation["documentation_media"]["url"]
        img_path = Path(base_path) / img_cfg["filename"]
        if not img_path.exists():
            st.warning(f"Image not found: {img_path}")
            return
        st.image(
            str(img_path),
            width=img_cfg.get("width"),
            caption=img_cfg.get("caption")
        )
    except KeyError:
        st.error(f"Missing config for image key: {key}")


def draw_time_arrow(width="700px", label="Time"):
    html = f"""
    <div style="width: 100%; text-align: left; margin-top: 5px;">
        <div style="position: relative; width: {width}; height: 20px;">
            <div style="
                position: absolute;
                top: 50%;
                left: 0%;
                right: 0%;
                height: 2px;
                background-color: black;">
            </div>
            <div style="
                position: absolute;
                right: 0%;
                top: 50%;
                transform: translateY(-50%);
                font-size: 20px;">
                ➤
            </div>
        </div>
        <div style="margin-top: 1px;">
            {label}
        </div>
    </div>
    """
    st.markdown(html, unsafe_allow_html=True)


# --------- FUNCTIONS TO GET DATA ----------------------

PANOPTES_HEADERS = {
    'Accept': 'application/vnd.api+json; version=1',
    'Content-Type': 'application/json',
}

def get_next_subject(workflow_id, token=None):
    """Fetch the next queued subject from Panoptes.
    With auth: returns a subject the user hasn't classified yet.
    Without auth: returns a random subject from the workflow.
    """
    headers = dict(PANOPTES_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = http_requests.get(
        f"{PANOPTES_URL}/api/subjects/queued",
        headers=headers,
        params={"workflow_id": workflow_id, "page_size": 1},
    )
    response.raise_for_status()
    subjects = response.json().get("subjects", [])
    if not subjects:
        return None
    return subjects[0]


def get_time_array_from_metadata(metadata):
    raw = metadata['time_data']
    times = np.array([datetime.datetime.fromisoformat(t) for t in json.loads(raw)])
    return times


def get_float_array_from_metadata(metadata, key='distance_data'):
    raw = metadata[key]
    array = np.array(json.loads(raw))
    return array


def get_td_data_from_metadata(metadata):
    time = get_time_array_from_metadata(metadata)
    distance = get_float_array_from_metadata(metadata, key='distance_data')
    time_dist = get_float_array_from_metadata(metadata, key='time_distance_data')
    run_diff = get_float_array_from_metadata(metadata, key='rundif_time_distance_data')
    return time, distance, time_dist, run_diff


def get_video_url(subject):
    for loc in subject["locations"]:
        for mime, url in loc.items():
            if mime.startswith("video"):
                return url
    return None

# --------- FUNCTION TO MOVE TO THE NEXT JET ---------------

def next_jet():
    """Fetch the next queued subject and store it in session state."""
    subject = get_next_subject(
        config["zooniverse_config"]["workflow_id"],
        token=st.session_state.get("oauth_token"),
    )
    if subject is None:
        st.success("No more subjects available!")
        st.stop()
    st.session_state["current_subject"] = subject
    st.session_state["selected_submit_option"] = None
    st.session_state["started_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    st.rerun()


# --------- ZOONIVERSE OAUTH FUNCTIONS --------------------

PANOPTES_URL = "https://panoptes.zooniverse.org"
PANOPTES_SCOPE = "user project classification subject public"

def get_oauth_login_url():
    oauth = st.secrets["zooniverse_oauth"]
    params = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": oauth["client_id"],
        "redirect_uri": oauth["redirect_uri"],
        "scope": PANOPTES_SCOPE,
    })
    return f"{PANOPTES_URL}/oauth/authorize?{params}"


def exchange_code_for_token(code):
    oauth = st.secrets["zooniverse_oauth"]
    response = http_requests.post(f"{PANOPTES_URL}/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": oauth["client_id"],
        "client_secret": oauth["client_secret"],
        "redirect_uri": oauth["redirect_uri"],
        "code": code,
    })
    response.raise_for_status()
    return response.json()


def get_authenticated_user(token):
    response = http_requests.get(f"{PANOPTES_URL}/api/me", headers={
        "Accept": "application/vnd.api+json; version=1",
        "Authorization": f"Bearer {token}",
    })
    response.raise_for_status()
    users = response.json().get("users", [])
    return users[0] if users else None


def create_classification(lines, comment, subject_id, started_at, token=None):
    headers = {
        "Accept": "application/vnd.api+json; version=1",
        "Content-Type": "application/json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    finished_at = datetime.datetime.now(datetime.timezone.utc).isoformat()

    classification = {
        "classifications": {
            "annotations": [
                {"task": "T0", "value": lines},
                {"task": "T1", "value": comment},
            ],
            "metadata": {
                "workflow_version": "1.0",
                "started_at": started_at,
                "finished_at": finished_at,
                "source": "IFE_time-distance",
                "utc_offset": "0",
                "user_agent": "SJH_IFE_time-distance/1.0 (Streamlit)",
                "user_language": "en",
            },
            "links": {
                "project": str(config["zooniverse_config"]["project_id"]),
                "workflow": str(config["zooniverse_config"]["workflow_id"]),
                "subjects": [str(subject_id)],
            },
            "completed": True,
        }
    }

    response = http_requests.post(
        f"{PANOPTES_URL}/api/classifications",
        json=classification,
        headers=headers,
    )
    response.raise_for_status()
    return classification, response.json()


# =========================================================
# -------------------- SESSION STATE ----------------------
# =========================================================

if "username" not in st.session_state:
    st.session_state["username"] = "guest"
if "oauth_token" not in st.session_state:
    st.session_state["oauth_token"] = None
if "started_at" not in st.session_state:
    st.session_state["started_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
if "selected_submit_option" not in st.session_state:
    st.session_state["selected_submit_option"] = None

# Fetch the first queued subject if we don't have one yet
if "current_subject" not in st.session_state:
    subject = get_next_subject(
        config["zooniverse_config"]["workflow_id"],
        token=st.session_state.get("oauth_token"),
    )
    if subject is None:
        st.error("No subjects available for this workflow.")
        st.stop()
    st.session_state["current_subject"] = subject

# =========================================================
# -------------------- LOGIN (OAuth) ----------------------
# =========================================================
main, right = st.columns([6, 3])
with main:
    st.title("Solar Jet Velocity Estimator")

# Handle OAuth callback: Panoptes redirects back with ?code=
query_params = st.query_params
if "code" in query_params and st.session_state["oauth_token"] is None:
    code = query_params["code"]
    try:
        token_data = exchange_code_for_token(code)
        st.session_state["oauth_token"] = token_data["access_token"]
        user = get_authenticated_user(token_data["access_token"])
        if user:
            st.session_state["username"] = user.get("login", user.get("display_name", "user"))
        # Re-fetch subject with auth so Panoptes returns unclassified subjects
        st.session_state.pop("current_subject", None)
        # Clear the code from the URL to prevent re-exchange on rerun
        st.query_params.clear()
        st.rerun()
    except Exception as e:
        st.error(f"Login failed: {e}")
        st.query_params.clear()

with right:
    with st.container(border=True):
        st.write(f"Logged in as: {st.session_state['username']}")

        if st.session_state["username"] == "guest":
            login_url = get_oauth_login_url()
            st.link_button("Log in with Zooniverse", login_url)
        else:
            if st.button("Log out"):
                st.session_state["username"] = "guest"
                st.session_state["oauth_token"] = None
                st.rerun()
        
        st.link_button("Talk", "https://www.zooniverse.org/projects/sophiemu/solar-jet-hunter/talk", width='stretch')
        st.link_button("Solar Jet Hunter (Zooniverse)", "https://www.zooniverse.org/projects/sophiemu/solar-jet-hunter", width='stretch')



# =========================================================
# ------------- LOAD DATA FOR CURRENT SUBJECT -------------
# =========================================================

current_subject = st.session_state["current_subject"]
current_subject_id = current_subject["id"]
metadata = current_subject["metadata"]
time, distance, time_dist, run_diff_td = get_td_data_from_metadata(metadata)

# read jet id to access local context media (not part of the subject)
current_jet_id = metadata['jet_id']
jet_year = current_jet_id[4:8]
context_path = Path(config['project_urls']['context_media']) / jet_year / f"{current_jet_id}_304" / f"{current_jet_id}_304.mp4"

# =========================================================
# ------------- UI CONTROLS: IMAGE OPTIONS ----------------
# =========================================================

with st.sidebar:
    st.title('Image display controls')
    with st.expander("ℹ️ About the controls"):
        st.write(documentation['sidebar_text']['control_text'])

    left_side, right_side = st.columns([1,1])

    with left_side:
        st.radio("Running difference", ["off", "on"], key="runningdiff")
    with right_side:
        st.radio("Scale", ["log", "linear"], key="scale")


# =========================================================
# -------------------- IMAGE CREATION ---------------------
# =========================================================

# Data can be intensity of running difference
# Running difference is always displayed in linear scale
rundiff_on = st.session_state.runningdiff == "on"
if not rundiff_on:
    z = time_dist
    cmap = cmap_aia
else:
    z = run_diff_td
    cmap = cmap_grey

# Convert datetime → numeric (seconds since start)
x_seconds = np.array([(xx - time[0]).total_seconds() for xx in time])
y = distance

# Choose data depending on scale (linear or log10)
# Running difference forces linear scale regardless of radio selection
effective_scale = "linear" if rundiff_on else st.session_state.scale
z_safe = np.where(z > 0, z, np.nan)
if effective_scale == "log":
    z_display = np.log10(z_safe)
else:
    z_display = z

# get the min and max values for display
z_min = float(np.nanmin(z_display))
z_max = float(np.nanmax(z_display))


# =========================================================
# ---------------- UI CONTROLS: SLIDER --------------------
# =========================================================

# Sliders
with st.sidebar:
    vmin, vmax = st.slider(label='Levels', min_value=z_min, max_value=z_max, value=(z_min, z_max))


# =========================================================
# -------------------- MAIN BODY --------------------------
# =========================================================

# Get image
image = get_norm_canvas_image_linear(z_display, vmin, vmax, cmap=cmap)

# Keep a framework reference to the image so Streamlit's media file manager
# doesn't garbage-collect it before the canvas component fetches it.
# The container is hidden via CSS to avoid displaying a duplicate image.
_img_anchor = st.container()
with _img_anchor:
    st.image(image, width=1)
st.markdown("<style>[data-testid='stImage']:has(img[width='1']) { display: none; }</style>", unsafe_allow_html=True)

# display help, context data

with main:
    st.write(documentation["main_text"]["main_text_01"])
    with st.expander("❔ Need some help with this task?"):
        st.write(documentation['main_text']['about_this_task']['intro_text'])
        inside_left, inside_middle, inside_right = st.columns([3, 3, 3])

        if "show_info" not in st.session_state:
            st.session_state.show_info = False

        with inside_left:
            if st.button("See more guidelines"):
                if st.session_state.show_info:
                    st.session_state.show_info = False
                else:
                    st.session_state.show_info = True

        if st.session_state.show_info:
            st.info(documentation['main_text']['about_this_task']['example_text1'])
            display_documentation_image(documentation, 'example_01')
            st.info(documentation['main_text']['about_this_task']['example_text2'])
            display_documentation_image(documentation, 'example_02')
            if st.button("Close guidelines"):
                st.session_state.show_info = False
                st.rerun()

        if "show_examples" not in st.session_state:
            st.session_state.show_examples = False

        with inside_middle:
            if st.button("See more examples"):
                if st.session_state.show_examples:
                    st.session_state.show_examples = False
                else:
                    st.session_state.show_examples = True

        if st.session_state.show_examples:
            example_image, example_text = st.columns([3, 3])
            with example_image:
                display_documentation_image(documentation, 'example_03')
            with example_text:
                st.info(documentation['main_text']['about_this_task']['example_text3'])
            example_image, example_text = st.columns([3, 3])
            with example_image:
                display_documentation_image(documentation, 'example_04')
            with example_text:
                st.info(documentation['main_text']['about_this_task']['example_text4'])
            example_image, example_text = st.columns([3, 3])
            with example_image:
                display_documentation_image(documentation, 'example_05')
            with example_text:
                st.info(documentation['main_text']['about_this_task']['example_text5'])
            if st.button("Close example list"):
                st.session_state.show_examples = False
                st.rerun()

        if "no_plot" not in st.session_state:
            st.session_state.no_plot = False
        with inside_right:
            if st.button("I don't see any plot!"):
                if st.session_state.no_plot:
                    st.session_state.no_plot = False
                else:
                    st.session_state.no_plot = True
        if st.session_state.no_plot:
            st.info("Sometimes, the display is not completely synchronised and do not show the plot. If you change one of the display parameters or draw a line, it will 'refresh' and show the plot.")


# =========================================================
# -------------------- RIGHT PANEL ------------------------
# =========================================================

with right:
    with st.container(border=True):
        st.write('#### More info about this jet')
        video_url = get_video_url(current_subject)
        if video_url:
            st.video(video_url)
        else:
            st.warning("No video available for this subject.")
        st.write('Play the video to see the jet developing in the associated box.')

    
# =========================================================
# -------------------- CANVAS -----------------------------
# =========================================================

with main:
    canvas_key = f"canvas_{current_subject_id}"
    canvas = st_canvas(
        background_image=image,
        update_streamlit=True,
        height=400,  # height=image.height,
        width=700,  # width=image.width*2,
        drawing_mode="line",
        stroke_width=2,
        stroke_color="cyan",
        key=canvas_key,
    )
    # Draw arrow for time
    # draw_time_arrow()

    # Add some documentation below the canvas
    st.write(" ")
    st.write("#### Frequently Asked Questions")
    with st.expander("ℹ️ What is a time-distance plot, and how is it produced?"):
        st.write(documentation["right_col_text"]["how_do_we_produce_td"]["text1"])
        display_documentation_image(documentation, 'img_td_01')
        st.write(documentation["right_col_text"]["how_do_we_produce_td"]["text2"])
        display_documentation_image(documentation, 'img_td_02')
        st.write(documentation["right_col_text"]["how_do_we_produce_td"]["text3"])
        display_documentation_image(documentation, 'img_td_03')
        st.write(documentation["right_col_text"]["how_do_we_produce_td"]["text4"])
        display_documentation_image(documentation, 'img_td_04')
        st.write(documentation["right_col_text"]["how_do_we_produce_td"]["text5"])
        display_documentation_image(documentation, 'img_td_05')
    with st.expander("ℹ️ Why are we doing this time-distance analysis?"):
        st.write(documentation["main_text"]["why_are_we_doing_this"]["text1"])
    with st.expander("ℹ️ Why are we doing this in another website, rather than in the official Solar Jet Hunter page on Zooniverse?"):
        st.write(documentation["main_text"]["why_ife"]["text1"])

    # add
    st.write(" ")
    st.write("#### Terms & Conditions")
    st.write("This project's data is stored within the Zooniverse database and is governed by the Zooniverse Terms & Conditions ([User Agreement and Privacy Policy](https://www.zooniverse.org/privacy) and [Security Policy](https://www.zooniverse.org/security)).")

# =========================================================
# ------------------- COORDINATE MAPPING ------------------
# =========================================================

def pixel_to_physical(px, py, x_seconds, y, width, height):
    # Map pixel → time (seconds since start, then to UTC datetime)
    t_sec = x_seconds[0] + (px / width) * (x_seconds[-1] - x_seconds[0])
    t = time[0] + datetime.timedelta(seconds=t_sec)
    # Map pixel → distance (invert y-axis: pixel 0 = top = max distance)
    y_val = y[0] + ((height - py) / height) * (y[-1] - y[0])
    return t, y_val


# =========================================================
# ------------------- EXTRACT LINES -----------------------
# =========================================================

lines = []

if canvas.json_data is not None:
    objects = canvas.json_data["objects"]

    for obj in objects:
        if obj["type"] == "line":
            t0, d0 = pixel_to_physical(obj["x1"], obj["y1"], x_seconds, y, image.width, image.height)
            t1, d1 = pixel_to_physical(obj["x2"], obj["y2"], x_seconds, y, image.width, image.height)

            lines.append({
                "x_start": float(obj["x1"]),
                "y_start": float(obj["y1"]),
                "x_end": float(obj["x2"]),
                "y_end": float(obj["y2"]),
                "time_start": t0.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                "dist_start": float(d0),
                "time_end": t1.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                "dist_end": float(d1),
            })

# =========================================================
# -------------------- SAVE CLASSIFICATION ----------------
# =========================================================

with st.sidebar:
    st.title("Submit classification")
    st.write("### If you are done drawing lines:")

    lines_drawn = lines is not None and len(lines) > 0
    # ---- Disable logic ----
    disable_submit_lines = not lines_drawn

    if st.button("Submit lines", disabled = disable_submit_lines, width='stretch', help="Disabled until lines are drawn"):
        if lines:
            try:
                payload, response = create_classification(
                    lines,
                    "",
                    current_subject_id,
                    st.session_state["started_at"],
                    token=st.session_state.get("oauth_token"),
                )
                st.success("Classification submitted!")
                # This will display the annotation json (for validation purpose here, should be commented in the final app)
                st.json(payload)
                # Reset started_at for next subject
                st.session_state["started_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            except Exception as e:
                st.error(f"Failed to submit classification: {e}")

            next_jet()
        else:
            st.warning("No line drawn. Please select one of the reasons below.")

    st.button("Submit lines & Talk", disabled = disable_submit_lines, width='stretch', help="Disabled until lines are drawn")

    st.write("### If you do not see any ejection:")
    st.write("Play the video of the jet on the right to assess the situation, then pick one of the options below.")
    with st.expander("❔ Need some help with this task?"):
        st.write(documentation["sidebar_text"]["no_ejection_info_text"]["text1"])
        st.info(documentation["sidebar_text"]["no_ejection_info_text"]["info1"])
        st.write(documentation["sidebar_text"]["no_ejection_info_text"]["text2"])
        st.info(documentation["sidebar_text"]["no_ejection_info_text"]["info2"])

    options = [
        "No jet in context movie",
        "Jet too faint",
        "Jet not aligned with the box",
        "Movie too short",
        "Something else"
    ]
    # 1. Single-choice selection (radio ensures only one)
    key_submission_option = f"selected_submit_option_{current_subject_id}"
    selected = st.radio("Select one option:", options, index=None, key=key_submission_option)  # ← no default selection
    # ---- Conditions for disabling submission ----
    no_option_selected = selected is None
    lines_drawn = lines is not None and len(lines) > 0
    # ---- Disable logic ----
    disable_submit = no_option_selected or lines_drawn
    # ---- Submit button ----
    if st.button("Submit", disabled=disable_submit, width='stretch',
                 help="Disabled when either no option is selected, or if lines exist"):
        # this next one should not be needed because we disabled the button for line drawn, but keeping it just in case right now
        if lines:
            st.warning("Submit disabled: you have drawn lines. Clear them to classify.")
        else:
            try:
                payload, response = create_classification(
                    "",
                    str(selected),
                    current_subject_id,
                    st.session_state["started_at"],
                    token=st.session_state.get("oauth_token"),
                )
                st.success("Classification submitted!")
                # This will display the annotation json (for validation purpose here, should be commented in the final app)
                st.json(payload)
                # Reset started_at for next subject
                st.session_state["started_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            except Exception as e:
                st.error(f"Failed to submit classification: {e}")
            next_jet()

    submit_and_talk = st.button("Submit & Talk", disabled=disable_submit, width='stretch',
                                help="Disabled when either no option is selected, or if lines exist")
