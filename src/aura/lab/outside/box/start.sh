#!/bin/bash
# Brings the desktop up, as root first and then as the person whose desktop it is.
if [ "$(id -u)" = 0 ]; then
  rm -f /run/dbus/pid /tmp/.X0-lock
  dbus-daemon --system --fork
  # GNOME asks these two services of a computer that was started the usual way. Stand-ins answer for them.
  python3 -m dbusmock --system --template logind > /dev/null 2>&1 &
  python3 -m dbusmock --system --template timedated > /dev/null 2>&1 &
  for s in login1 timedate1; do until dbus-send --system --print-reply --dest=org.freedesktop.DBus / org.freedesktop.DBus.NameHasOwner string:org.freedesktop.$s 2>/dev/null | grep -q true; do sleep 0.1; done; done
  mkdir -p /run/systemd/system            # or timedatectl won't even ask
  mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
  exec setpriv --reuid 1000 --regid 1000 --init-groups env -i HOME=/home/user USER=user LOGNAME=user SHELL=/bin/bash LANG=en_US.UTF-8 TZ="$TZ" PATH=/usr/local/bin:/usr/bin:/bin:/usr/local/sbin:/usr/sbin:/sbin:/usr/games bash "$0"
fi
cd "$HOME"
export DISPLAY=:0 XDG_RUNTIME_DIR=/run/user/1000 XDG_SESSION_TYPE=x11 XDG_SESSION_CLASS=user XDG_CURRENT_DESKTOP=ubuntu:GNOME XDG_SESSION_DESKTOP=ubuntu GNOME_SHELL_SESSION_MODE=ubuntu \
  GNOME_DESKTOP_SESSION_ID=this-is-deprecated GNOME_ACCESSIBILITY=1 QT_ACCESSIBILITY=1 SAL_USE_VCLPLUGIN=gtk3 LIBGL_ALWAYS_SOFTWARE=1 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus
export -p > /tmp/.session
Xvfb :0 -screen 0 1920x1080x24 -nolisten tcp > /tmp/x.log 2>&1 &
dbus-daemon --session --address="$DBUS_SESSION_BUS_ADDRESS" --fork
until xdpyinfo > /dev/null 2>&1; do sleep 0.1; done
pulseaudio --start --exit-idle-time=-1 --load="module-null-sink sink_name=speaker" > /dev/null 2>&1
gsettings set org.gnome.desktop.interface toolkit-accessibility true
gsettings set org.gnome.desktop.interface enable-animations false
gsettings set org.gnome.desktop.screensaver lock-enabled false
gsettings set org.gnome.desktop.session idle-delay 0
gsettings set org.gnome.desktop.lockdown disable-lock-screen true     # or GNOME tells everyone at the start that it can't
/usr/libexec/at-spi-bus-launcher --launch-immediately > /dev/null 2>&1 &
gnome-shell --x11 > /tmp/shell.log 2>&1 &
/usr/libexec/gsd-xsettings > /dev/null 2>&1 &
/usr/libexec/gsd-media-keys > /dev/null 2>&1 &
touch /tmp/.up
wait
