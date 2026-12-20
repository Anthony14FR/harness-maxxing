# A small GTK 3 window for the Xvfb tests of the Linux element tree (x11_xvfb_test.go, -tags xvfb):
# a button that counts its presses and an entry, both written to the file given as argument.
import sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

out, title = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "HL Test"
presses = 0

def save(*_):
    with open(out, "w") as f:
        f.write(f"presses={presses}\ntext={entry.get_text()}\n")

def pressed(_):
    global presses
    presses += 1
    label.set_text(f"Pressed {presses}")
    save()

win = Gtk.Window(title=title)
win.set_default_size(420, 200)
win.move(60, 80)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
button = Gtk.Button(label="Press me")
button.connect("clicked", pressed)
entry = Gtk.Entry(placeholder_text="Your name")
entry.connect("changed", save)
label = Gtk.Label(label="Not pressed")
for w in (button, entry, label):
    box.pack_start(w, False, False, 0)
win.add(box)
win.connect("destroy", Gtk.main_quit)
win.show_all()
save()
Gtk.main()
