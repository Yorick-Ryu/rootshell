import Combine
import Foundation
import Security
import UIKit
import os.log

#if !targetEnvironment(macCatalyst) && !os(visionOS)
@MainActor
final class CodexCompletionPushManager: ObservableObject {
    static let shared = CodexCompletionPushManager()

    nonisolated static let enabledKey = "codexCompletionPushEnabled"
    nonisolated static let gatewayURLKey = "codexCompletionPushGatewayURL"

    @Published private(set) var isEnabled: Bool
    @Published private(set) var isRegistered = false
    @Published private(set) var isWorking = false
    @Published private(set) var statusMessage: String?

    private static let logger = Logger(subsystem: "com.rootshell", category: "CodexCompletionPush")
    nonisolated static let productionGatewayURL = "https://push.rootshell.com"
    nonisolated static let installerURL = "https://raw.githubusercontent.com/Yorick-Ryu/rootshell/feature/async-codex-completion-push/plugins/rootshell-codex-notify/scripts/rootshell_codex_notify.py"
    private var deviceToken: String?

    private init() {
        isEnabled = UserDefaults.standard.bool(forKey: Self.enabledKey)
    }

    var gatewayURL: URL? {
        let configured = UserDefaults.standard.string(forKey: Self.gatewayURLKey)
        guard let url = URL(string: configured?.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty
                            ?? Self.productionGatewayURL),
              url.scheme?.lowercased() == "https",
              url.host?.isEmpty == false else { return nil }
        return url
    }

    var setupCommand: String? {
        guard let gatewayURL, let token = KeychainManager.shared.loadCodexCompletionPushToken() else {
            return nil
        }
        guard let data = try? JSONEncoder().encode(HookConfiguration(
            gatewayUrl: gatewayURL.absoluteString,
            token: token
        )) else { return nil }
        let encodedConfig = data.base64EncodedString()
        let script = "~/.codex/rootshell-notify/rootshell_codex_notify.py"
        return [
            "install -d -m 700 ~/.codex/rootshell-notify",
            "curl --fail --silent --show-error --location --proto '=https' '\(Self.installerURL)' -o \(script)",
            "chmod 700 \(script)",
            "python3 \(script) --install-config-base64 '\(encodedConfig)' --send-test",
        ].joined(separator: " && ")
    }

    func setEnabled(_ enabled: Bool) async {
        guard enabled != isEnabled, !isWorking else { return }
        isWorking = true
        defer { isWorking = false }

        if enabled {
            guard gatewayURL != nil else {
                statusMessage = String(localized: "The push gateway URL is invalid.")
                return
            }
            do {
                if KeychainManager.shared.loadCodexCompletionPushToken() == nil {
                    try KeychainManager.shared.saveCodexCompletionPushToken(Self.makeSendToken())
                }
            } catch {
                statusMessage = error.localizedDescription
                return
            }

            guard await NotificationManager.shared.requestPermissions() else {
                statusMessage = String(localized: "Notifications are not allowed for Rootshell.")
                return
            }
            isEnabled = true
            UserDefaults.standard.set(true, forKey: Self.enabledKey)
            statusMessage = String(localized: "Waiting for an APNs device token…")
            UIApplication.shared.registerForRemoteNotifications()
            if let deviceToken { await register(token: deviceToken) }
            return
        }

        guard let sendToken = KeychainManager.shared.loadCodexCompletionPushToken() else {
            finishDisabling()
            return
        }
        do {
            try await removeRegistration(sendToken: sendToken)
            try KeychainManager.shared.deleteCodexCompletionPushToken()
            finishDisabling()
        } catch {
            statusMessage = String(localized: "Could not turn off remote notifications: \(error.localizedDescription)")
        }
    }

    func receivedAPNsDeviceToken(_ data: Data) async {
        let token = data.map { String(format: "%02x", $0) }.joined()
        deviceToken = token
        guard isEnabled else { return }
        await register(token: token)
    }

    func sendTestNotification() async {
        guard let gatewayURL,
              let sendToken = KeychainManager.shared.loadCodexCompletionPushToken() else { return }
        isWorking = true
        defer { isWorking = false }
        do {
            var request = URLRequest(url: gatewayURL.appending(path: "v1/notifications/codex-complete"))
            request.httpMethod = "POST"
            request.setValue("Bearer \(sendToken)", forHTTPHeaderField: "Authorization")
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(CompletionRequest(
                eventId: "test-\(UUID().uuidString)",
                sessionId: "test",
                projectName: "Rootshell",
                summary: String(localized: "Rootshell test notification.")
            ))
            let (_, response) = try await Self.session.data(for: request)
            try Self.requireSuccess(response)
            statusMessage = String(localized: "Test notification sent.")
        } catch {
            statusMessage = String(localized: "Test notification failed: \(error.localizedDescription)")
        }
    }

    private func register(token: String) async {
        guard let gatewayURL,
              let sendToken = KeychainManager.shared.loadCodexCompletionPushToken(),
              let topic = Bundle.main.bundleIdentifier else { return }
        isWorking = true
        defer { isWorking = false }
        do {
            var request = URLRequest(url: gatewayURL.appending(path: "v1/devices/current"))
            request.httpMethod = "PUT"
            request.setValue("Bearer \(sendToken)", forHTTPHeaderField: "Authorization")
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(DeviceRegistration(
                apnsToken: token,
                topic: topic,
                environment: Self.apnsEnvironment,
                locale: Locale.current.identifier
            ))
            let (_, response) = try await Self.session.data(for: request)
            try Self.requireSuccess(response)
            isRegistered = true
            statusMessage = String(localized: "This device is ready for Codex completion notifications.")
        } catch {
            isRegistered = false
            statusMessage = String(localized: "Device registration failed: \(error.localizedDescription)")
            Self.logger.error("Device registration failed: \(error.localizedDescription)")
        }
    }

    private func removeRegistration(sendToken: String) async throws {
        guard let gatewayURL else { throw PushError.invalidGateway }
        var request = URLRequest(url: gatewayURL.appending(path: "v1/devices/current"))
        request.httpMethod = "DELETE"
        request.setValue("Bearer \(sendToken)", forHTTPHeaderField: "Authorization")
        let (_, response) = try await Self.session.data(for: request)
        try Self.requireSuccess(response)
    }

    private func finishDisabling() {
        isEnabled = false
        isRegistered = false
        UserDefaults.standard.set(false, forKey: Self.enabledKey)
        statusMessage = String(localized: "Remote Codex notifications are off.")
    }

    private static func makeSendToken() throws -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = bytes.withUnsafeMutableBytes { buffer in
            SecRandomCopyBytes(kSecRandomDefault, buffer.count, buffer.baseAddress!)
        }
        guard status == errSecSuccess else {
            throw PushError.randomGenerationFailed
        }
        return "rsp_" + Data(bytes).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    private static var session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 12
        configuration.timeoutIntervalForResource = 15
        configuration.waitsForConnectivity = false
        return URLSession(configuration: configuration)
    }()

    // Every iOS entitlement shipped by this project uses the production APNs
    // environment, including Debug builds. Build configuration is therefore
    // not a reliable proxy for the token's APNs environment.
    private static let apnsEnvironment = "production"

    private static func requireSuccess(_ response: URLResponse) throws {
        guard let http = response as? HTTPURLResponse,
              (200..<300).contains(http.statusCode) else {
            throw PushError.serverRejected
        }
    }
}

private struct DeviceRegistration: Encodable {
    let apnsToken: String
    let topic: String
    let environment: String
    let locale: String
}

private struct HookConfiguration: Encodable {
    let gatewayUrl: String
    let token: String
}

private struct CompletionRequest: Encodable {
    let eventId: String
    let sessionId: String
    let projectName: String
    let summary: String
}

private enum PushError: LocalizedError {
    case invalidGateway
    case randomGenerationFailed
    case serverRejected

    var errorDescription: String? {
        switch self {
        case .invalidGateway: String(localized: "Invalid push gateway URL.")
        case .randomGenerationFailed: String(localized: "Could not create a secure send token.")
        case .serverRejected: String(localized: "The push gateway rejected the request.")
        }
    }
}

private extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}
#endif
