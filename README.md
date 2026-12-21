# BoxDeck

Phone remote for multiboxing EQOA (eqoaclassic.com) on Windows. It brings any
game window to the front and types keys or chat commands into one, some or all
of them.

<p align="center">
  <img src="docs/main.png" width="260" alt="Main screen: window tiles, action buttons, per-window spell bar and send row">
  <img src="docs/setup.png" width="260" alt="Setup: character name per window, timing and action buttons">
  <img src="docs/edit.png" width="260" alt="Editing the Follow me action script">
</p>

<p align="center"><sub>Main screen · Setup · Editing an action. Shown in <code>--demo</code> mode with sample character names.</sub></p>

## Run

1. Unzip anywhere and double-click `Start BoxDeck.bat` (needs Python 3; no packages).
2. Allow it through Windows Firewall on **Private** networks when asked.
3. Open the "On your phone" address it prints. The `?k=` part is the password;
   the phone remembers it, so you can add the page to your home screen.

`Start BoxDeck.bat --demo` shows the page with four pretend windows and sends nothing.

## Telling BoxDeck which character is in which window

**Automatic (Chrome or Edge windows):** right-click the window's title bar (or the
empty space beside the tabs) -> **Name window...** and call it `EQOA Firemage`,
`EQOA Earthmage` and so on. Keep "EQOA" in the name so BoxDeck still finds the
window. BoxDeck reads the name from the title, so it is right even after
restarting BoxDeck or the browser session. An installed web-app window has no
"Name window" option; identify that one with the step-by-step button.

**Step by step:** Setup -> **Identify windows step by step**. BoxDeck brings each
window forward in turn and asks who is on screen.

A typed name wins over a title name and stays with its window until that window is closed. The up arrow in
Setup only changes tile order; it does not change which name belongs to which window.

## One controller for all four windows (game setting, no BoxDeck needed)

In **each** game window: Options → Extended → **Controller Focus = Pad 1**, and
turn **Capture Controller** on. Then only the window in front reads the pad, so
tapping a tile in BoxDeck moves the controller to that character.

## Spell bar

Each window has a row: ▲ ▼ move the selection on its ability bar (Up/Down
arrows), ◀ ▶ switch bars (Left/Right arrows), **Cast** uses the selected entry
(E). BoxDeck switches to that window, presses the key, and switches back to your
front window. If you remapped those keys in the game's Controls page, the
buttons will not match.

## Action scripts

One step per line. A line is typed into chat and sent, unless it starts with:

- `key:` - press a key or chord: `key:TAB`, `key:SHIFT+TAB`, `key:F5`, `key:SPACE`; add `*3` to repeat (`key:DOWN*3`)
- `wait:` - pause in milliseconds

`{leader}` = character in the front window, `{me}` = character receiving the
line, `{each}` = repeat the line for every other character.

Key names: A-Z, 0-9, F1-F12, TAB, ENTER, ESC, SPACE, BACKSPACE, BACKTICK, UP,
DOWN, LEFT, RIGHT, HOME, END, PGUP, PGDN, INSERT, DELETE, SHIFT, CTRL, ALT.

## If something misbehaves

- **Letters trigger game actions instead of landing in chat**: raise "after opening chat" in Setup.
- **Dropped characters**: raise "per typed character".
- **A key press is ignored**: raise "key hold".
- **Wrong window gets input**: BoxDeck stops a script if the target window loses
  focus, so don't click around on the PC while one is running.

Settings live in `boxdeck.json` next to the script (port, key, names, buttons).
It holds your phone key, so it is in `.gitignore` and never committed; BoxDeck
creates a fresh one on first run.
