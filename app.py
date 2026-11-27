import streamlit as st
import numpy as np
import matplotlib.pyplot as plt
import requests
import math
import pandas as pd
from datetime import datetime
import os
from PIL import Image
import io

# --- إعدادات الصفحة ---
st.set_page_config(
    page_title="AN/MPQ-64 Tactical Radar & Terrain Plotter",
    page_icon="📡",
    layout="centered"
)

st.markdown("<h2 style='text-align: center; color: #f1f2f6; margin-bottom: 2px;'>AN/MPQ-64 Radar Plotter</h2>", unsafe_allow_html=True)
st.markdown("<p style='text-align: center; color: #94a3b8; font-size: 13px; margin-top: 0;'>1cm = 2km Scale | Real Terrain & Masking Simulator</p>", unsafe_allow_html=True)
st.markdown("<h4 style='text-align: center; color: #ffa502; font-style: italic; margin-top: 4px;'>قوات الدفاع الجوي - إهداء النقيب محمود سامي</h4>", unsafe_allow_html=True)
st.markdown("---")

LOG_FILE = "radar_locations_log.csv"
MAX_RANGE_KM = 40.0

# --- الشريط الجانبي: الإعدادات والسجل ---
st.sidebar.header("⚙️ إعدادات الموقع والرادار")

df_log = None
saved_options = ["موقع جديد (يدوي)"]
if os.path.exists(LOG_FILE):
    try:
        df_log = pd.read_csv(LOG_FILE)
        if not df_log.empty:
            for idx, row in df_log.iterrows():
                saved_options.append(f"{idx+1}: {row['التوقيت']} | {row['خط العرض (Lat)']} , {row['خط الطول (Lon)']}")
    except Exception:
        df_log = None

selected_saved = st.sidebar.selectbox("📂 استرجاع موقع محفوظ:", saved_options)

default_lat, default_lon, default_radar_alt = 29.9668, 32.5498, 10.0
if selected_saved != "موقع جديد (يدوي)" and df_log is not None:
    try:
        idx = int(selected_saved.split(":")[0]) - 1
        row = df_log.iloc[idx]
        default_lat = float(row["خط العرض (Lat)"])
        default_lon = float(row["خط الطول (Lon)"])
        default_radar_alt = float(row["ارتفاع الرادار (م)"])
    except Exception:
        pass

lat = st.sidebar.number_input("خط العرض (Lat)", value=default_lat, format="%.4f")
lon = st.sidebar.number_input("خط الطول (Lon)", value=default_lon, format="%.4f")
radar_alt = st.sidebar.number_input("ارتفاع الرادار فوق سطح الأرض/البحر (م)", value=default_radar_alt, format="%.1f")

# --- غلاف ارتفاع الهدف (Ht) ---
if "target_alt" not in st.session_state:
    st.session_state.target_alt = 100.0

st.markdown("##### Target Altitude Envelope ($H_t$):")
c1, c2, c3, c4 = st.columns(4)
with c1:
    if st.button("50m", use_container_width=True, type="primary" if st.session_state.target_alt == 50.0 else "secondary"):
        st.session_state.target_alt = 50.0
with c2:
    if st.button("100m", use_container_width=True, type="primary" if st.session_state.target_alt == 100.0 else "secondary"):
        st.session_state.target_alt = 100.0
with c3:
    if st.button("300m", use_container_width=True, type="primary" if st.session_state.target_alt == 300.0 else "secondary"):
        st.session_state.target_alt = 300.0
with c4:
    if st.button("500m", use_container_width=True, type="primary" if st.session_state.target_alt == 500.0 else "secondary"):
        st.session_state.target_alt = 500.0

target_alt = st.session_state.target_alt

if st.sidebar.button("💾 حفظ الموقع بالسجل", use_container_width=True):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    new_data = pd.DataFrame(
        [[timestamp, lat, lon, radar_alt, target_alt]],
        columns=["التوقيت", "خط العرض (Lat)", "خط الطول (Lon)", "ارتفاع الرادار (م)", "ارتفاع الهدف (م)"]
    )
    if os.path.exists(LOG_FILE):
        new_data.to_csv(LOG_FILE, mode="a", header=False, index=False, encoding="utf-8-sig")
    else:
        new_data.to_csv(LOG_FILE, index=False, encoding="utf-8-sig")
    st.sidebar.success("تم حفظ الموقع بالسجل.")

# --- دوال الحساب الجغرافي والتضاريس ---
def destination_point(c_lat, c_lon, dist_km, az_deg):
    r_earth = 6371.0
    lat1 = math.radians(c_lat)
    lon1 = math.radians(c_lon)
    brng = math.radians(az_deg)
    ang_dist = dist_km / r_earth

    lat2 = math.asin(
        math.sin(lat1) * math.cos(ang_dist) +
        math.cos(lat1) * math.sin(ang_dist) * math.cos(brng)
    )
    lon2 = lon1 + math.atan2(
        math.sin(brng) * math.sin(ang_dist) * math.cos(lat1),
        math.cos(ang_dist) - math.sin(lat1) * math.sin(lat2)
    )
    return math.degrees(lat2), math.degrees(lon2)

def fetch_elevations_batch(coords):
    """استعلام الارتفاعات على دفعات عبر Open-Elevation لتقليل زمن الانتظار."""
    elevations = [None] * len(coords)
    chunk_size = 80
    headers = {"Content-Type": "application/json", "Accept": "application/json"}

    for start in range(0, len(coords), chunk_size):
        chunk = coords[start:start + chunk_size]
        payload = {"locations": [{"latitude": pt[0], "longitude": pt[1]} for pt in chunk]}
        try:
            resp = requests.post(
                "https://api.open-elevation.com/api/v1/lookup",
                json=payload,
                headers=headers,
                timeout=8.0
            )
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                for i, item in enumerate(results):
                    if start + i < len(elevations) and "elevation" in item:
                        elevations[start + i] = float(item["elevation"])
        except Exception:
            pass
    return elevations

@st.cache_data(show_spinner=False, ttl=3600)
def scan_real_terrain(c_lat, c_lon, r_alt, t_alt):
    """مسح التضاريس الفعلية وحساب مدى الكشف وزوايا الحجب لكل درجة (0..359)."""
    sample_azs = list(range(0, 360, 10))  # 36 اتجاهاً (كل 10 درجات) لتوازن ممتاز بين الدقة والسرعة
    sample_dists = [5, 10, 15, 20, 25, 30, 35, 40]  # 8 مسافات حتى 40 كم

    coords = []
    meta = []
    for az in sample_azs:
        for d in sample_dists:
            plat, plon = destination_point(c_lat, c_lon, d, az)
            coords.append((plat, plon))
            meta.append((az, d))

    raw_elevs = fetch_elevations_batch(coords)
    api_success = any(e is not None for e in raw_elevs)

    # تنظيم الارتفاعات حسب السمت والمسافة
    grid = {az: {} for az in sample_azs}
    for (az, d), el in zip(meta, raw_elevs):
        grid[az][d] = el if el is not None else 0.0

    # حساب المدى الفعّال ونقطة الحجب لكل سمت مُقاس
    sampled_ranges = {}
    sampled_masked = {}
    sampled_elev_at_limit = {}
    sampled_peak_elev = {}
    sampled_mask_deg = {}

    # معامل الانكسار الجوي القياسي (4/3 Earth Radius)
    k_factor = 4.0 / 3.0
    r_eff_m = 6371000.0 * k_factor

    for az in sample_azs:
        effective_max_r = MAX_RANGE_KM
        is_masked = False
        limit_elev = grid[az][sample_dists[-1]]
        peak_elev = max(grid[az].values())
        max_mask_angle_deg = 0.0

        # ارتفاع الرادار الفعلي فوق مستوى البحر (تقريبي بجمع ارتفاع موقع الرادار + ارتفاع هوائي/مرتفع الرادار)
        radar_base_elev = grid[az][sample_dists[0]] + r_alt

        for d in sample_dists:
            terrain_h = grid[az][d]
            dist_m = d * 1000.0
            # انحناء الأرض الفعّال عند المسافة d
            earth_drop_m = (dist_m ** 2) / (2.0 * r_eff_m)

            # ارتفاع العائق التضاريسي مقارنة بمستوى خط البصر من الرادار
            # إذا كان ارتفاع التضاريس + انحناء الأرض أعلى من خط الرؤية إلى هدف على ارتفاع t_alt عند المدى الأقصى:
            los_target_h = radar_base_elev + t_alt * (d / MAX_RANGE_KM) - earth_drop_m
            mask_ang_rad = math.atan2(max(0.0, terrain_h - (radar_base_elev - earth_drop_m)), dist_m)
            mask_ang_deg = math.degrees(mask_ang_rad)
            if mask_ang_deg > max_mask_angle_deg:
                max_mask_angle_deg = mask_ang_deg

            # تحقّق الحجب: عندما تتجاوز قمة التضاريس مسار الأشعة المنخفضة للهدف
            if terrain_h > (radar_base_elev + t_alt * 0.35) and mask_ang_deg > 0.4:
                effective_max_r = float(d)
                is_masked = True
                limit_elev = terrain_h
                break

        sampled_ranges[az] = effective_max_r
        sampled_masked[az] = is_masked
        sampled_elev_at_limit[az] = limit_elev
        sampled_peak_elev[az] = peak_elev
        sampled_mask_deg[az] = round(max_mask_angle_deg, 1)

    # استيفاء كامل لـ 360 درجة
    full_az = np.arange(360)
    xp = np.array(sample_azs + [360])
    fp_r = np.array([sampled_ranges[a] for a in sample_azs] + [sampled_ranges[0]])
    fp_el = np.array([sampled_elev_at_limit[a] for a in sample_azs] + [sampled_elev_at_limit[0]])
    fp_pk = np.array([sampled_peak_elev[a] for a in sample_azs] + [sampled_peak_elev[0]])
    fp_mk = np.array([sampled_mask_deg[a] for a in sample_azs] + [sampled_mask_deg[0]])

    max_ranges = np.interp(full_az, xp, fp_r)
    elevations = np.interp(full_az, xp, fp_el)
    peak_elevs = np.interp(full_az, xp, fp_pk)
    mask_angles = np.interp(full_az, xp, fp_mk)

    masked_sectors = np.zeros(360, dtype=bool)
    for az in sample_azs:
        if sampled_masked[az]:
            for sub in range(az, min(360, az + 10)):
                masked_sectors[sub] = True

    return full_az, max_ranges, masked_sectors, elevations, peak_elevs, mask_angles, api_success

# --- جلب خريطة حقيقية مجمعة حول الإحداثي كخلفية تحت الدائرة ---
def deg2num(lat_deg, lon_deg, zoom):
    lat_rad = math.radians(lat_deg)
    n = 2.0 ** zoom
    xtile = int((lon_deg + 180.0) / 360.0 * n)
    ytile = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return xtile, ytile

@st.cache_data(show_spinner=False, ttl=3600)
def fetch_map_background(c_lat, c_lon, zoom=9):
    """جلب شبكة 3x3 من بلاطات الخريطة الحقيقية حول الموقع."""
    try:
        cx, cy = deg2num(c_lat, c_lon, zoom)
        tile_size = 256
        canvas = Image.new("RGBA", (tile_size * 3, tile_size * 3), (15, 23, 30, 255))
        headers = {"User-Agent": "SentinelRadarPlotter/1.0"}
        got_any = False

        for dx in [-1, 0, 1]:
            for dy in [-1, 0, 1]:
                tx = cx + dx
                ty = cy + dy
                url = f"https://a.basemaps.cartocdn.com/dark_all/{zoom}/{tx}/{ty}.png"
                r = requests.get(url, headers=headers, timeout=4.0)
                if r.status_code == 200:
                    tile = Image.open(io.BytesIO(r.content)).convert("RGBA")
                    canvas.paste(tile, ((dx + 1) * tile_size, (dy + 1) * tile_size))
                    got_any = True

        return canvas if got_any else None
    except Exception:
        return None

# --- زر البدء الرئيسي ---
if "scan_ready" not in st.session_state:
    st.session_state.scan_ready = True

run_btn = st.button("🚀 بدء المسح الفعلي ورسم دائرة الكشف", use_container_width=True, type="primary")
if run_btn:
    st.session_state.scan_ready = True

if st.session_state.scan_ready:
    with st.spinner("📡 جاري مسح التضاريس الفعلية للإحداثي وحساب الحجب..."):
        azimuths, max_ranges, masked_sectors, elevations, peak_elevs, mask_angles, api_ok = scan_real_terrain(
            lat, lon, radar_alt, target_alt
        )
        map_img = fetch_map_background(lat, lon, zoom=9)

    if not api_ok:
        st.warning("⚠️ تعذر الوصول الفوري لخدمة ارتفاعات التضاريس الخارجية حالياً (قد يكون هناك ضغط على الخادم أو انقطاع مؤقت). أعد الضغط على زر المسح أو تحقق من الاتصال.")

    st.markdown("##### 🎯 المؤشر اليدوي (Beam Steering Azimuth):")
    beam_az = st.slider("الازيموث بالدرجات:", 0, 359, 210, label_visibility="collapsed")
    beam_mils = int(round(beam_az * (6400.0 / 360.0)))

    cur_range = float(max_ranges[beam_az])
    cur_elev = float(elevations[beam_az])
    cur_peak = float(peak_elevs[beam_az])
    cur_mask_deg = float(mask_angles[beam_az])
    is_masked = bool(masked_sectors[beam_az])

    paper_cm = cur_range / 2.0  # مقياس 1 سم = 2 كم
    paper_mm = int(round(paper_cm * 10.0))
    scope_pct = int(round((cur_range / MAX_RANGE_KM) * 100.0))
    min_detect_alt = int(round(cur_elev + target_alt))
    sector_status = "محجوب تضاريسياً (Masking)" if is_masked else "مكشوف (Clear Line)"

    # --- بطاقات البيانات اللحظية ---
    col1, col2 = st.columns(2)
    with col1:
        st.markdown(f"""
        <div style="background-color: #1e293b; padding: 12px; border-radius: 8px; border: 1px solid #334155;">
            <span style="color: #94a3b8; font-size: 12px;">Beam Azimuth</span><br>
            <span style="color: #f8fafc; font-size: 22px; font-weight: bold;">{beam_az}°</span><br>
            <span style="color: #22d3ee; font-size: 14px;">{beam_mils} MILS</span>
        </div>
        """, unsafe_allow_html=True)
    with col2:
        st.markdown(f"""
        <div style="background-color: #1e293b; padding: 12px; border-radius: 8px; border: 1px solid #334155;">
            <span style="color: #94a3b8; font-size: 12px;">Paper Plot (1cm = 2km)</span><br>
            <span style="color: #f8fafc; font-size: 22px; font-weight: bold;">{paper_cm:.1f} cm</span><br>
            <span style="color: #22d3ee; font-size: 14px;">{paper_mm} mm on ruler</span>
        </div>
        """, unsafe_allow_html=True)

    st.write("")
    col3, col4 = st.columns(2)
    with col3:
        st.markdown(f"""
        <div style="background-color: #1e293b; padding: 12px; border-radius: 8px; border: 1px solid #334155;">
            <span style="color: #94a3b8; font-size: 12px;">Effective Range</span><br>
            <span style="color: #f8fafc; font-size: 20px; font-weight: bold;">{cur_range:.1f} km</span><br>
            <span style="color: #fbbf24; font-size: 13px;">{scope_pct}% of 40km scope</span>
        </div>
        """, unsafe_allow_html=True)
    with col4:
        st.markdown(f"""
        <div style="background-color: #1e293b; padding: 12px; border-radius: 8px; border: 1px solid #334155;">
            <span style="color: #94a3b8; font-size: 12px;">Min Detect Alt (Ht={int(target_alt)}m)</span><br>
            <span style="color: #f8fafc; font-size: 20px; font-weight: bold;">{min_detect_alt} m</span><br>
            <span style="color: #fbbf24; font-size: 13px;">Mask Angle: {cur_mask_deg:.1f}°</span>
        </div>
        """, unsafe_allow_html=True)

    st.markdown(f"""
    <div style="background-color: #0f172a; padding: 10px 12px; border-radius: 8px; border: 1px solid #334155; margin-top: 10px;">
        <span style="color: #94a3b8; font-size: 12px;">Sector Status:</span>
        <span style="color: {'#f87171' if is_masked else '#34d399'}; font-weight: bold;">{sector_status}</span><br>
        <span style="color: #94a3b8; font-size: 12px;">Point Elevation:</span>
        <span style="color: #f8fafc; font-weight: bold;">{cur_elev:.0f} m</span> &nbsp;|&nbsp;
        <span style="color: #94a3b8; font-size: 12px;">Max Sector Elev:</span>
        <span style="color: #f8fafc; font-weight: bold;">{cur_peak:.0f} m</span> &nbsp;|&nbsp;
        <span style="color: #94a3b8; font-size: 12px;">Range:</span>
        <span style="color: #f8fafc; font-weight: bold;">{cur_range:.1f} km</span>
    </div>
    """, unsafe_allow_html=True)

    # --- رسم الخريطة الشفافة تحت دائرة الكشف في نظام إحداثيات ديكارتي (كم) ليتطابق الرسم تماماً ---
    fig, ax = plt.subplots(figsize=(6.5, 6.5))
    fig.patch.set_facecolor("#0b1120")
    ax.set_facecolor("#0b1120")

    limit_km = MAX_RANGE_KM * 1.15
    ax.set_xlim(-limit_km, limit_km)
    ax.set_ylim(-limit_km, limit_km)
    ax.set_aspect("equal")

    # عرض الخريطة كخلفية شفافة إذا تم جلبها
    if map_img is not None:
        # تقريباً يغطي zoom=9 عند خط عرض ~30 درجة حوالي ~110 كم عبر 3 بلاطات، نعرض جزءاً متناسقاً مع مدى 40 كم
        w, h = map_img.size
        crop_ratio = 0.55
        crop_box = (
            int(w * (0.5 - crop_ratio / 2)),
            int(h * (0.5 - crop_ratio / 2)),
            int(w * (0.5 + crop_ratio / 2)),
            int(h * (0.5 + crop_ratio / 2))
        )
        cropped_map = map_img.crop(crop_box)
        ax.imshow(
            np.asarray(cropped_map),
            extent=[-limit_km, limit_km, -limit_km, limit_km],
            alpha=0.45,
            zorder=1
        )

    # دوائر المدى (10، 20، 30، 40 كم)
    for r_tick in [10, 20, 30, 40]:
        circle = plt.Circle((0, 0), r_tick, color="#64748b", fill=False, linestyle="--", linewidth=0.7, alpha=0.65, zorder=2)
        ax.add_patch(circle)
        ax.text(0.6, r_tick + 0.6, f"{r_tick}km", color="#cbd5e1", fontsize=7.5, zorder=5)

    # خطوط الاتجاهات الرئيسية (0، 90، 180، 270)
    ax.plot([-limit_km, limit_km], [0, 0], color="#475569", linewidth=0.6, alpha=0.5, zorder=2)
    ax.plot([0, 0], [-limit_km, limit_km], color="#475569", linewidth=0.6, alpha=0.5, zorder=2)
    ax.text(0, limit_km * 0.92, "0° (N)", color="#f8fafc", ha="center", va="center", fontsize=8.5, fontweight="bold", zorder=5)
    ax.text(limit_km * 0.92, 0, "90° (E)", color="#f8fafc", ha="center", va="center", fontsize=8.5, fontweight="bold", zorder=5)
    ax.text(0, -limit_km * 0.92, "180° (S)", color="#f8fafc", ha="center", va="center", fontsize=8.5, fontweight="bold", zorder=5)
    ax.text(-limit_km * 0.92, 0, "270° (W)", color="#f8fafc", ha="center", va="center", fontsize=8.5, fontweight="bold", zorder=5)

    # تحويل السمت والمدى إلى إحداثيات (x, y) بالكيلومتر حيث 0° شمال ويزيد باتجاه عقارب الساعة
    az_rad = np.radians(azimuths)
    x_env = max_ranges * np.sin(az_rad)
    y_env = max_ranges * np.cos(az_rad)

    ax.fill(x_env, y_env, color="#06b6d4", alpha=0.22, label="Radar Coverage", zorder=3)
    ax.plot(x_env, y_env, color="#22d3ee", linewidth=2.0, zorder=4)

    # تظليل قطاعات الحجب باللون الأحمر
    for a in range(360):
        if masked_sectors[a] and max_ranges[a] < MAX_RANGE_KM:
            r_start = max_ranges[a]
            r_end = MAX_RANGE_KM
            th1 = math.radians(a - 0.5)
            th2 = math.radians(a + 0.5)
            xs = [
                r_start * math.sin(th1),
                r_end * math.sin(th1),
                r_end * math.sin(th2),
                r_start * math.sin(th2)
            ]
            ys = [
                r_start * math.cos(th1),
                r_end * math.cos(th1),
                r_end * math.cos(th2),
                r_start * math.cos(th2)
            ]
            ax.fill(xs, ys, color="#ef4444", alpha=0.45, edgecolor="none", zorder=3)

    # رسم المؤشر اليدوي ونقطة نهايته
    b_rad = math.radians(beam_az)
    bx = cur_range * math.sin(b_rad)
    by = cur_range * math.cos(b_rad)
    ax.plot([0, bx], [0, by], color="#f59e0b", linewidth=2.5, zorder=6)
    ax.scatter([bx], [by], color="#ffffff", edgecolor="#f59e0b", linewidth=2, s=75, zorder=7)

    ax.set_title(
        f"Lat: {lat:.4f}, Lon: {lon:.4f} | Ht: {int(target_alt)}m | Cursor: {beam_az}° ({cur_range:.1f}km)",
        color="#f8fafc", fontsize=9, fontweight="bold", pad=10
    )
    ax.set_xticks([])
    ax.set_yticks([])

    st.pyplot(fig, use_container_width=True)

if os.path.exists(LOG_FILE):
    with st.expander("📋 عرض سجل المواقع المحفوظة سابقاً"):
        st.dataframe(pd.read_csv(LOG_FILE), use_container_width=True)
