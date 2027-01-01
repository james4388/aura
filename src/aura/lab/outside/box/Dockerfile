# A Linux desktop like the one OSWorld's tasks were written for, in an ordinary container: GNOME's own apps and
# LibreOffice on a screen that only exists in memory. Made for Aura's lab; nothing in it is set up for real use.
# The first part is LibreOffice alone, which also saves finished files for the tasks that are about the file.
FROM ubuntu:22.04 AS office
ENV DEBIAN_FRONTEND=noninteractive LANG=en_US.UTF-8 TZ=UTC
RUN apt-get update && apt-get install -y --no-install-recommends \
      locales tzdata fonts-liberation fonts-dejavu-core fonts-noto-core fonts-noto-cjk fonts-crosextra-carlito fonts-crosextra-caladea \
      libreoffice-calc libreoffice-impress libreoffice-writer \
    && locale-gen en_US.UTF-8 && rm -rf /var/lib/apt/lists/*

FROM office
RUN apt-get update && apt-get install -y --no-install-recommends \
      sudo dbus dbus-x11 xvfb x11-utils x11-xserver-utils xdotool wmctrl xclip imagemagick procps file bc unzip zip curl wget vim nano expect bzip2 \
      at-spi2-core python3 python3-gi python3-pyatspi gir1.2-atspi-2.0 \
      gnome-shell gnome-session-bin gnome-settings-daemon gnome-control-center gnome-terminal nautilus eog evince gedit gvfs gvfs-backends libgtk-3-bin xdg-utils dconf-cli yaru-theme-gtk yaru-theme-icon yaru-theme-gnome-shell \
      ubuntu-session gnome-shell-extension-ubuntu-dock gnome-shell-extension-desktop-icons-ng ubuntu-wallpapers librsvg2-common adwaita-icon-theme-full fonts-ubuntu python3-dbusmock \
      pulseaudio pulseaudio-utils libreoffice-gtk3 \
    && rm -rf /var/lib/apt/lists/*
RUN useradd -m -s /bin/bash -u 1000 user && echo 'user:password' | chpasswd && usermod -aG sudo,audio user \
    && mkdir -p /run/user/1000 /run/dbus && chown 1000:1000 /run/user/1000 && chmod 700 /run/user/1000 \
    && install -d -o 1000 -g 1000 /home/user/Desktop /home/user/Documents /home/user/Downloads /home/user/Pictures \
    && ln -s /usr/bin/python3 /usr/local/bin/python
COPY start.sh hand.py pyautogui.py /opt/aura/
RUN cp /opt/aura/pyautogui.py /usr/lib/python3/dist-packages/
# LibreOffice without the tip of the day, and without asking about the format at each save
COPY --chown=1000:1000 office.xcu /home/user/.config/libreoffice/4/user/registrymodifications.xcu
RUN chown -R 1000:1000 /home/user/.config
CMD ["bash", "/opt/aura/start.sh"]
