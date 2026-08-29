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

    @Published private(set) var isEnabled: Bool
    @Published private(set) var isRegistered = false
    @Published private(set) var isWorking = false
    @Published private(set) var isCreatingSetupCommand = false
    @Published private(set) var statusMessage: String?

    private static let logger = Logger(subsystem: "com.rootshell", category: "CodexCompletionPush")
    nonisolated static let productionGatewayURL = "https://rootshell.tofly.app"
    private var deviceToken: String?

    private init() {
        isEnabled = UserDefaults.standard.bool(forKey: Self.enabledKey)
    }

    private var gatewayURL: URL {
        URL(string: Self.productionGatewayURL)!
    }

    func createSetupCommand() async -> String? {
        guard isRegistered,
              !isCreatingSetupCommand,
              let sendToken = KeychainManager.shared.loadCodexCompletionPushToken() else {
            return nil
        }
        isCreatingSetupCommand = true
        defer { isCreatingSetupCommand = false }

        do {
            var request = URLRequest(url: gatewayURL.appending(path: "v1/installations"))
            request.httpMethod = "POST"
            request.setValue("Bearer \(sendToken)", forHTTPHeaderField: "Authorization")
            let (data, response) = try await Self.session.data(for: request)
            try Self.requireSuccess(response)
            let installation = try JSONDecoder().decode(InstallationResponse.self, from: data)
            guard installation.code.count == 22,
                  installation.code.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-") }) else {
                throw PushError.serverRejected
            }
            return "curl -fsSL \(gatewayURL.absoluteString)/i/\(installation.code) | sh"
        } catch {
            statusMessage = error.localizedDescription
            Self.logger.error("Installation command creation failed: \(error.localizedDescription)")
            return nil
        }
    }

    func setEnabled(_ enabled: Bool) async {
        guard enabled != isEnabled, !isWorking else { return }
        isWorking = true
        defer { isWorking = false }

        if enabled {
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

    private func register(token: String) async {
        guard let sendToken = KeychainManager.shared.loadCodexCompletionPushToken(),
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
        var request = URLRequest(url: gatewayURL.appending(path: "v1/devices/current"))
        request.httpMethod = "DELETE"
        request.setValue("Bearer \(sendToken)", forHTTPHeaderField: "Authorization")
        let (_, response) = try await Self.session.data(for: request)
        try Self.requireSuccess(response)
    }

    private func finishDisabling() {
        isEnabled = false
        isRegistered = false
        isCreatingSetupCommand = false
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

    // APNs development profiles issue sandbox tokens while distribution
    // profiles issue production tokens. Read the value supplied by the active
    // build configuration so locally signed builds use the matching endpoint.
    private static var apnsEnvironment: String {
        let configured = Bundle.main.object(forInfoDictionaryKey: "RootshellAPNSEnvironment") as? String
        return configured == "sandbox" ? "sandbox" : "production"
    }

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

private struct InstallationResponse: Decodable {
    let code: String
    let expiresAt: Int
}

private enum PushError: LocalizedError {
    case randomGenerationFailed
    case serverRejected

    var errorDescription: String? {
        switch self {
        case .randomGenerationFailed: String(localized: "Could not create a secure send token.")
        case .serverRejected: String(localized: "The push gateway rejected the request.")
        }
    }
}
#endif
