#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SPEC_FILE="${PROJECT_ROOT}/build/ai_smart_ram_manager.spec"
DIST_DIR="${PROJECT_ROOT}/dist"
APP_NAME="ai-smart-ram-manager"
APP_BIN_NAME="AI_Smart_RAM_Manager"
APP_VERSION="${APP_VERSION:-1.0.0}"
LINUX_VENV="${LINUX_VENV:-${HOME}/.cache/ai-smart-ram-manager-venv}"

INSTALL_DEPS=0
DEB_ONLY=0
APPIMAGE_ONLY=0

for arg in "$@"; do
  case "${arg}" in
    --install-deps) INSTALL_DEPS=1 ;;
    --deb-only) DEB_ONLY=1 ;;
    --appimage-only) APPIMAGE_ONLY=1 ;;
    *)
      echo "Bilinmeyen parametre: ${arg}" >&2
      echo "Kullanim: $0 [--install-deps] [--deb-only] [--appimage-only]" >&2
      exit 1
      ;;
  esac
done

mkdir -p "${DIST_DIR}"

# Windows .venv ile cakismamasi icin yalnizca native Linux venv kullan
if [[ -x "${PROJECT_ROOT}/.venv/bin/python" ]]; then
  VENV_PYTHON="${PROJECT_ROOT}/.venv/bin/python"
else
  if [[ ! -x "${LINUX_VENV}/bin/python" ]]; then
    echo "[0/3] Linux derleme sanal ortami olusturuluyor: ${LINUX_VENV}"
    python3 -m venv "${LINUX_VENV}"
  fi
  VENV_PYTHON="${LINUX_VENV}/bin/python"
fi

# 64-bit (x86_64/amd64) dogrulamasi
ARCH_BITS="$("${VENV_PYTHON}" -c 'import struct; print(struct.calcsize("P") * 8)')"
if [[ "${ARCH_BITS}" != "64" ]]; then
  echo "64-bit Python gereklidir, bulunan: ${ARCH_BITS}-bit" >&2
  exit 1
fi

if [[ "${INSTALL_DEPS}" -eq 1 ]]; then
  echo "[0/3] Linux derleme bagimliliklari kuruluyor..."
  "${VENV_PYTHON}" -m pip install --upgrade pip
  "${VENV_PYTHON}" -m pip install -r "${PROJECT_ROOT}/requirements-build.txt"
fi

if ! "${VENV_PYTHON}" -c "import PyInstaller" >/dev/null 2>&1; then
  echo "PyInstaller kurulu degil. Calistirin: $0 --install-deps" >&2
  exit 1
fi

# DrvFs (/mnt/c) uzerinde symlink / chmod sorunlarini onlemek ve Windows dist/ klasorunu
# ezmemek icin native Linux gecici staging dizini kullan
STAGE_DIR="$(mktemp -d -t ai-smart-ram-build-XXXXXX)"
trap 'rm -rf "${STAGE_DIR}"' EXIT

WORK_DIR="${STAGE_DIR}/work"
STAGE_DIST="${STAGE_DIR}/dist"
OUT_DIR="${STAGE_DIST}/${APP_BIN_NAME}"

echo "[1/3] PyInstaller ile Linux x86_64 calistirilabilir paketi derleniyor..."
"${VENV_PYTHON}" -m PyInstaller --noconfirm --workpath "${WORK_DIR}" --distpath "${STAGE_DIST}" "${SPEC_FILE}"

if [[ ! -f "${OUT_DIR}/${APP_BIN_NAME}" ]]; then
  echo "Derleme tamamlandi ancak calistirilabilir dosya bulunamadi: ${OUT_DIR}/${APP_BIN_NAME}" >&2
  exit 1
fi

echo "[2/3] .desktop girisi ve paket dosyalari hazirlaniyor..."
DESKTOP_FILE="${STAGE_DIR}/${APP_NAME}.desktop"
cat > "${DESKTOP_FILE}" <<EOF
[Desktop Entry]
Type=Application
Name=AI Smart RAM Manager
Comment=Smart RAM manager and Task Manager style desktop app
Exec=/usr/bin/${APP_NAME}
Icon=${APP_NAME}
Terminal=false
StartupWMClass=${APP_BIN_NAME}
Categories=System;Utility;Monitor;
EOF

BUILT_SOMETHING=0

# .deb paketleme (appimagetool dalindan bagimsiz)
if [[ "${APPIMAGE_ONLY}" -eq 0 ]]; then
  if command -v dpkg-deb >/dev/null 2>&1; then
    echo "[3/3] Debian (.deb) amd64 paketi olusturuluyor..."
    DEB_ROOT="${STAGE_DIR}/${APP_NAME}_${APP_VERSION}_amd64"
    DEB_OUT="${DIST_DIR}/${APP_NAME}_${APP_VERSION}_amd64.deb"

    mkdir -p "${DEB_ROOT}/DEBIAN" \
             "${DEB_ROOT}/opt/${APP_NAME}" \
             "${DEB_ROOT}/usr/bin" \
             "${DEB_ROOT}/usr/share/applications" \
             "${DEB_ROOT}/usr/share/icons/hicolor/256x256/apps"

    cp -a "${OUT_DIR}/." "${DEB_ROOT}/opt/${APP_NAME}/"
    chmod 0755 "${DEB_ROOT}/opt/${APP_NAME}/${APP_BIN_NAME}"
    ln -sf "/opt/${APP_NAME}/${APP_BIN_NAME}" "${DEB_ROOT}/usr/bin/${APP_NAME}"
    cp "${DESKTOP_FILE}" "${DEB_ROOT}/usr/share/applications/${APP_NAME}.desktop"
    chmod 0644 "${DEB_ROOT}/usr/share/applications/${APP_NAME}.desktop"
    cp "${PROJECT_ROOT}/assets/logo.png" "${DEB_ROOT}/usr/share/icons/hicolor/256x256/apps/${APP_NAME}.png"
    chmod 0644 "${DEB_ROOT}/usr/share/icons/hicolor/256x256/apps/${APP_NAME}.png"

    INSTALLED_SIZE="$(du -sk "${DEB_ROOT}/opt" "${DEB_ROOT}/usr" | awk '{s+=$1} END {print s}')"

    cat > "${DEB_ROOT}/DEBIAN/control" <<EOF
Package: ${APP_NAME}
Version: ${APP_VERSION}
Section: utils
Priority: optional
Architecture: amd64
Installed-Size: ${INSTALLED_SIZE}
Maintainer: Team Gelecegi Tasarlayanlar <dev@gelecegitasarlayanlar.org>
Homepage: https://github.com/Team-Gelecegi-Tasarlayanlar/AI_Smart_RAM_Manager_DataBase
Description: AI Smart RAM Manager - cross-platform smart memory manager
 Task Manager style desktop application with live CPU/RAM/Disk/Network/GPU
 telemetry, startup management, app classification database, and intelligent
 RAM/OOM intervention controls.
EOF
    chmod 0755 "${DEB_ROOT}/DEBIAN"
    chmod 0644 "${DEB_ROOT}/DEBIAN/control"

    rm -f "${DEB_OUT}"
    dpkg-deb --root-owner-group --build "${DEB_ROOT}" "${DEB_OUT}"
    echo ".deb paketi olusturuldu: ${DEB_OUT}"
    BUILT_SOMETHING=1
  else
    echo "Uyari: dpkg-deb bulunamadi; .deb olusturulamadi." >&2
  fi
fi

# AppImage paketleme (istege bagli)
if [[ "${DEB_ONLY}" -eq 0 ]] && command -v appimagetool >/dev/null 2>&1; then
  echo "[3/3] AppImage paketi olusturuluyor..."
  APPDIR="${STAGE_DIR}/AppDir"
  mkdir -p "${APPDIR}/usr/bin" \
           "${APPDIR}/usr/share/applications" \
           "${APPDIR}/usr/share/icons/hicolor/256x256/apps"
  cp -a "${OUT_DIR}/." "${APPDIR}/usr/bin/"
  cp "${PROJECT_ROOT}/assets/logo.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/${APP_NAME}.png"
  cp "${PROJECT_ROOT}/assets/logo.png" "${APPDIR}/${APP_NAME}.png"
  cp "${DESKTOP_FILE}" "${APPDIR}/usr/share/applications/${APP_NAME}.desktop"
  cp "${DESKTOP_FILE}" "${APPDIR}/${APP_NAME}.desktop"
  sed -i "s|^Exec=.*|Exec=${APP_BIN_NAME}|" "${APPDIR}/usr/share/applications/${APP_NAME}.desktop"
  sed -i "s|^Exec=.*|Exec=${APP_BIN_NAME}|" "${APPDIR}/${APP_NAME}.desktop"

  cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "$0")")"
exec "${HERE}/usr/bin/AI_Smart_RAM_Manager" "$@"
EOF
  chmod +x "${APPDIR}/AppRun"

  APPIMAGE_OUT="${DIST_DIR}/${APP_BIN_NAME}-${APP_VERSION}-x86_64.AppImage"
  appimagetool "${APPDIR}" "${APPIMAGE_OUT}"
  echo "AppImage olusturuldu: ${APPIMAGE_OUT}"
  BUILT_SOMETHING=1
fi

if [[ "${BUILT_SOMETHING}" -eq 0 ]]; then
  echo "Uyari: dpkg-deb veya appimagetool bulunamadi; paket olusturulamadi." >&2
  exit 1
fi
