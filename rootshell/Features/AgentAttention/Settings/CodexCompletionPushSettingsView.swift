import SwiftUI
import UIKit

#if !targetEnvironment(macCatalyst) && !os(visionOS)
struct CodexCompletionPushSettingsView: View {
    @ObservedObject private var manager = CodexCompletionPushManager.shared
    @State private var installationCommand: String?
    @State private var copied = false

    var body: some View {
        List {
            Section {
                Toggle(isOn: Binding(
                    get: { manager.isEnabled },
                    set: { enabled in Task { await manager.setEnabled(enabled) } }
                )) {
                    HStack(spacing: 12) {
                        SettingsIcon(systemName: "bell.badge.waveform")
                        Text("Remote Codex Notifications")
                    }
                }
                .disabled(manager.isWorking)
                .themedRow()

                if manager.isWorking {
                    HStack {
                        ProgressView()
                        Text("Updating notification registration…")
                            .foregroundColor(.secondary)
                    }
                    .themedRow()
                } else if let status = manager.statusMessage {
                    Text(status)
                        .font(.caption)
                        .foregroundColor(manager.isRegistered || !manager.isEnabled ? .secondary : .orange)
                        .themedRow()
                }
            } header: {
                Text("Notifications")
            } footer: {
                Text("Enable this first to register this iPhone and show the Codex Hook installation steps.")
            }

            if manager.isEnabled {
                Section {
                    CodexSetupStep(
                        number: 1,
                        title: "Open Terminal on the computer where you run Codex.",
                        detail: "The Hook must be installed on each computer that should notify this iPhone."
                    )

                    CodexSetupStep(
                        number: 2,
                        title: "Run the installation command.",
                        detail: "It downloads, installs, and trusts the notification Hook, creates a separate send token for this computer, and sends a test notification."
                    )

                    if let installationCommand {
                        ScrollView(.horizontal, showsIndicators: true) {
                            Text(verbatim: installationCommand)
                                .font(.system(.caption, design: .monospaced))
                                .lineLimit(1)
                                .textSelection(.enabled)
                        }
                        .themedRow()

                        Button {
                            UIPasteboard.general.string = installationCommand
                            copied = true
                        } label: {
                            Label(copied ? "Copied" : "Copy Installation Command",
                                  systemImage: copied ? "checkmark" : "doc.on.doc")
                        }
                        .themedRow()
                    }

                    Button {
                        Task { await refreshInstallationCommand() }
                    } label: {
                        HStack {
                            if manager.isCreatingSetupCommand { ProgressView() }
                            Label("Refresh", systemImage: "arrow.clockwise")
                        }
                    }
                    .disabled(!manager.isRegistered || manager.isCreatingSetupCommand)
                    .themedRow()
                } header: {
                    Text("Install on Your Computer")
                } footer: {
                    Text("Each command works once and expires after 10 minutes. Copy a new one for every computer.")
                }
                .task(id: manager.isRegistered) {
                    guard manager.isRegistered, installationCommand == nil else { return }
                    await refreshInstallationCommand()
                }
            }
        }
        .themedList()
        .navigationTitle("Codex Completion Notifications")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func refreshInstallationCommand() async {
        copied = false
        installationCommand = await manager.createSetupCommand()
    }
}

private struct CodexSetupStep: View {
    let number: Int
    let title: LocalizedStringKey
    let detail: LocalizedStringKey

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Text(verbatim: "\(number)")
                .font(.caption.bold())
                .foregroundStyle(.white)
                .frame(width: 24, height: 24)
                .background(Color.accentColor, in: Circle())

            VStack(alignment: .leading, spacing: 4) {
                Text(title)
                    .font(.body.weight(.medium))
                Text(detail)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .themedRow()
    }
}
#endif
