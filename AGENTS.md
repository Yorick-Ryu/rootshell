# Rootshell development notes

## Build and install on a personal iPhone

Use the `rootshell-AppStore` scheme with the `DebugAppStore` configuration for
personal-device builds. Do not substitute `Debug`: that configuration uses the
distribution team (`D97ZME3ET2`) and the `com.kk2.rootshell` bundle IDs, so it
will fail when that team is not signed in.

`DebugAppStore` is already configured for the personal development team
`HYB659G8FH` and these bundle IDs:

- App: `com.yorick.rootshell.dev`
- Widget: `com.yorick.rootshell.dev.SessionActivityWidget`
- VPN extension: `com.yorick.rootshell.dev.vpntunnel`

Find both identifiers for the connected phone:

```sh
xcrun devicectl list devices
xcodebuild -project rootshell.xcodeproj \
  -scheme rootshell-AppStore \
  -configuration DebugAppStore \
  -showdestinations
```

The `xcodebuild` destination ID is the Apple device UDID shown by
`-showdestinations`. The `devicectl` commands use the CoreDevice identifier
shown by `devicectl list devices`; these identifiers are not interchangeable.

Build for the physical device:

```sh
xcodebuild -project rootshell.xcodeproj \
  -scheme rootshell-AppStore \
  -configuration DebugAppStore \
  -destination 'id=<device-udid>' \
  -clonedSourcePackagesDirPath <healthy-package-cache> \
  -allowProvisioningUpdates \
  -derivedDataPath /tmp/rootshell-device-derived \
  build
```

If the default DerivedData package checkout is incomplete (for example,
`network_ios-rootshell/Package.swift` is missing), use a separate healthy Swift
package cache with `-clonedSourcePackagesDirPath`. Resolve dependencies into it
first if necessary:

```sh
xcodebuild -resolvePackageDependencies \
  -project rootshell.xcodeproj \
  -scheme rootshell-AppStore \
  -clonedSourcePackagesDirPath /tmp/rootshell-spm
```

After a successful build, install and launch the app:

```sh
xcrun devicectl device install app \
  --device <core-device-identifier> \
  /tmp/rootshell-device-derived/Build/Products/DebugAppStore-iphoneos/rootshell.app

xcrun devicectl device process launch \
  --device <core-device-identifier> \
  com.yorick.rootshell.dev
```

Keep the phone unlocked, paired, and in Developer Mode. Automatic signing must
have access to the Apple account for team `HYB659G8FH`.
