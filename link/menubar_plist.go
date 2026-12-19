package main

// The Info.plist of the menu bar app lives in a file built on every OS: the server runs `harness-link mac-info-plist`
// to put exactly this text in the zip it hands out, so the app is not rewritten at its first run.

const (
	menubarLabel = "com.harnessmaxxing.link.menubar" // LaunchAgent label and bundle identifier of the app
	menubarRev   = "11"                               // the app is rewritten only when this changes (its permissions stay)
)

// infoPlist is the Info.plist of the menu bar app; installBackground rewrites the app when the installed one differs.
const infoPlist = `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleIdentifier</key><string>` + menubarLabel + `</string>
	<key>CFBundleName</key><string>Harness Link</string>
	<key>CFBundleDisplayName</key><string>Harness Link</string>
	<key>CFBundleExecutable</key><string>Harness Link</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleVersion</key><string>` + menubarRev + `</string>
	<key>CFBundleShortVersionString</key><string>` + menubarRev + `</string>
	<key>LSUIElement</key><true/>
	<key>LSMinimumSystemVersion</key><string>11.0</string>
	<key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
`
