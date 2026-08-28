import SwiftUI
import UIKit

#if !targetEnvironment(macCatalyst) && !os(visionOS)
struct CodexCompletionPushSettingsView: View {
    @ObservedObject private var manager = CodexCompletionPushManager.shared
    @AppStorage(CodexCompletionPushManager.gatewayURLKey)
    private var gatewayURL = CodexCompletionPushManager.productionGatewayURL
    @State private var copied = false

    var body: some View {
        List {
            Section {
                TextField("https://push.example.com", text: $gatewayURL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                    .disabled(manager.isEnabled)
                    .themedRow()
            } header: {
                Text("Push Gateway")
            } footer: {
                Text("Use the Rootshell gateway or a compatible self-hosted deployment. The address is locked while notifications are enabled so registration and delivery cannot diverge.")
            }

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
            } footer: {
                Text("A fail-open asynchronous Codex Stop hook sends a completion event through APNs. It never approves commands, continues a turn, or waits for a response from this device.")
            }

            if manager.isEnabled, let command = manager.setupCommand {
                Section {
                    Text(command)
                        .font(.system(.caption, design: .monospaced))
                        .textSelection(.enabled)
                        .themedRow()

                    Button {
                        UIPasteboard.general.string = command
                        copied = true
                    } label: {
                        Label(copied ? "Copied" : "Copy Setup Command",
                              systemImage: copied ? "checkmark" : "doc.on.doc")
                    }
                    .themedRow()

                    Button {
                        Task { await manager.sendTestNotification() }
                    } label: {
                        Label("Send Test Notification", systemImage: "bell.badge")
                    }
                    .disabled(!manager.isRegistered || manager.isWorking)
                    .themedRow()
                } header: {
                    Text("Codex Setup")
                } footer: {
                    Text("Run this command once on the remote host. It downloads the Rootshell hook over HTTPS, installs it as an asynchronous Codex Stop hook, trusts that exact hook definition, saves the device-scoped send token, and sends a test notification. The command contains a secret that can only send completion notifications to this installation of Rootshell.")
                }
            }

            Section {
                LabeledContent("Notification content", value: "Codex completion summary")
                    .themedRow()
                LabeledContent("Delivery", value: "Asynchronous")
                    .themedRow()
            } header: {
                Text("Privacy")
            } footer: {
                Text("The current Codex CLI Stop hook's last_assistant_message is sent transiently for the notification body, with common credential forms redacted and APNs length limits enforced. It is not stored. Prompts, terminal output, and commands are not sent. The gateway stores the APNs device token and a hash of the send token; turn identifiers are retained briefly only to prevent duplicates.")
            }
        }
        .themedList()
        .navigationTitle("Codex Completion Notifications")
        .navigationBarTitleDisplayMode(.inline)
    }
}
#endif
