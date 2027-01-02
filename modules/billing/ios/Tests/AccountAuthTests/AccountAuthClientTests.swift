import Foundation
import XCTest
@testable import AccountAuth

/// Answers every request of the client under test; nothing here touches a network or a real account project.
final class StubProtocol: URLProtocol {
    struct Seen {
        let url: URL
        let method: String
        let headers: [String: String]
        let body: [String: Any]
    }

    nonisolated(unsafe) static var seen: [Seen] = []
    nonisolated(unsafe) static var answer: (URLRequest) throws -> (Int, String) = { _ in (200, "{}") }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var data = request.httpBody ?? Data()
        if let stream = request.httpBodyStream {
            stream.open()
            var buffer = [UInt8](repeating: 0, count: 4_096)
            while stream.hasBytesAvailable {
                let count = stream.read(&buffer, maxLength: buffer.count)
                if count <= 0 { break }
                data.append(buffer, count: count)
            }
            stream.close()
        }
        let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        Self.seen.append(Seen(url: request.url!, method: request.httpMethod ?? "", headers: request.allHTTPHeaderFields ?? [:],
                              body: body))
        do {
            let (status, text) = try Self.answer(request)
            let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(text.utf8))
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}

final class AccountAuthClientTests: XCTestCase {
    private let confirmation = "https://api.example.test/account/confirmed"

    override func setUp() {
        StubProtocol.seen = []
        StubProtocol.answer = { _ in (200, "{}") }
    }

    private func client(origin: String? = "https://project.example.test", key: String = "public-key") -> AccountAuthClient {
        AccountAuthClient(origin: origin.flatMap(URL.init(string:)), publicKey: key, protocolClasses: [StubProtocol.self])
    }

    private func answer(_ status: Int, _ body: String = "{}") {
        StubProtocol.answer = { _ in (status, body) }
    }

    // MARK: Registration and e-mail confirmation

    func testSignUpPostsToTheOwnProjectWithAVerifiedHTTPSRedirect() async {
        let result = await client().signUp(email: "a@example.test", password: "secret-123", redirectTo: confirmation)
        XCTAssertEqual(.signedUp, result)
        let request = StubProtocol.seen[0]
        XCTAssertEqual("POST", request.method)
        XCTAssertEqual("project.example.test", request.url.host)
        XCTAssertEqual("/auth/v1/signup", request.url.path)
        XCTAssertTrue(request.url.query?.contains("redirect_to=") == true)
        XCTAssertEqual("public-key", request.headers["apikey"])
        XCTAssertEqual("a@example.test", request.body["email"] as? String)
    }

    func testSignUpAndResendNeverSendAnUnverifiedRedirectTarget() async {
        for target in ["niknolig://auth/confirmed", "http://api.example.test/account/confirmed",
                       "https://api.example.test/other", "https://user@api.example.test/account/confirmed"] {
            let signUp = await client().signUp(email: "a@example.test", password: "secret-123", redirectTo: target)
            let resend = await client().resendConfirmation(email: "a@example.test", redirectTo: target)
            XCTAssertEqual(.notConfigured, signUp, target)
            XCTAssertEqual(.notConfigured, resend, target)
        }
        XCTAssertTrue(StubProtocol.seen.isEmpty)
    }

    func testSignUpRejectionsAreTyped() async {
        answer(422, #"{"error_code":"user_already_exists"}"#)
        let duplicate = await client().signUp(email: "a@example.test", password: "secret-123", redirectTo: confirmation)
        XCTAssertEqual(.alreadyRegistered, duplicate)
        answer(422, #"{"error_code":"weak_password"}"#)
        let weak = await client().signUp(email: "a@example.test", password: "secret-123", redirectTo: confirmation)
        XCTAssertEqual(.weakPassword, weak)
        answer(400, #"{"error_code":"signup_disabled"}"#)
        let disabled = await client().signUp(email: "a@example.test", password: "secret-123", redirectTo: confirmation)
        XCTAssertEqual(.configRejected, disabled)
    }

    func testResendConfirmationAsksForANewSignupMail() async {
        let result = await client().resendConfirmation(email: "a@example.test", redirectTo: confirmation)
        XCTAssertEqual(.confirmationResent, result)
        XCTAssertEqual("/auth/v1/resend", StubProtocol.seen[0].url.path)
        XCTAssertEqual("signup", StubProtocol.seen[0].body["type"] as? String)
    }

    func testRegistrationInputIsValidatedBeforeAnyRequest() {
        XCTAssertNotNil(AccountAuthClient.inputError(email: "", password: "secret-123", confirmation: "secret-123"))
        XCTAssertEqual(AccountAuthResult.invalidEmail.message,
                       AccountAuthClient.inputError(email: "no-at-sign", password: "secret-123", confirmation: "secret-123"))
        XCTAssertEqual(AccountAuthResult.weakPassword.message,
                       AccountAuthClient.inputError(email: "a@example.test", password: "short", confirmation: "short"))
        XCTAssertNotNil(AccountAuthClient.inputError(email: "a@example.test", password: "secret-123", confirmation: "other-123"))
        XCTAssertNil(AccountAuthClient.inputError(email: "a@example.test", password: "secret-123", confirmation: "secret-123"))
    }

    // MARK: Sign-in, sign-out, session restoration

    func testSignInUsesThePasswordGrantAndReturnsBothTokens() async {
        answer(200, #"{"access_token":"jwt","refresh_token":"r"}"#)
        let result = await client().signIn(email: "a@example.test", password: "secret-123")
        XCTAssertEqual(.success(accessToken: "jwt", refreshToken: "r"), result)
        XCTAssertEqual("grant_type=password", StubProtocol.seen[0].url.query)
        XCTAssertEqual("/auth/v1/token", StubProtocol.seen[0].url.path)
    }

    func testSignInSeparatesServerAnswersFromConnectivityLoss() async {
        let cases: [(Int, String, AccountAuthResult)] = [
            (400, #"{"error_code":"invalid_credentials"}"#, .invalidCredentials),
            (400, #"{"error_code":"email_not_confirmed"}"#, .emailNotConfirmed),
            (400, #"{"error_code":"invalid_api_key"}"#, .configRejected),
            (429, "{}", .rateLimited),
            (503, "", .serverError),
            (404, "", .failed),
            (200, #"{"no_token":true}"#, .failed),
        ]
        for (status, body, expected) in cases {
            answer(status, body)
            let result = await client().signIn(email: "a@example.test", password: "secret-123")
            XCTAssertEqual(expected, result, "\(status) \(body)")
        }
        StubProtocol.answer = { _ in throw URLError(.timedOut) }
        let timedOut = await client().signIn(email: "a@example.test", password: "secret-123")
        XCTAssertEqual(.timedOut, timedOut)
        StubProtocol.answer = { _ in throw URLError(.serverCertificateUntrusted) }
        let tls = await client().signIn(email: "a@example.test", password: "secret-123")
        XCTAssertEqual(.tlsError, tls)
        StubProtocol.answer = { _ in throw URLError(.notConnectedToInternet) }
        let offline = await client().signIn(email: "a@example.test", password: "secret-123")
        XCTAssertEqual(.networkError, offline)
        XCTAssertTrue(AccountAuthResult.networkError.isRetryable)
        XCTAssertFalse(AccountAuthResult.invalidCredentials.isRetryable)
    }

    func testUnconfiguredClientNeverOpensAConnection() async {
        for unconfigured in [client(origin: nil), client(key: "")] {
            let result = await unconfigured.signIn(email: "a@example.test", password: "secret-123")
            XCTAssertEqual(.notConfigured, result)
        }
        XCTAssertTrue(StubProtocol.seen.isEmpty)
    }

    func testRestoreRefreshesWithTheStoredTokenAndEndsTheSessionWhenItIsRejected() async {
        answer(200, #"{"access_token":"new","refresh_token":"rotated"}"#)
        let renewed = await client().refresh("old")
        XCTAssertEqual(.success(accessToken: "new", refreshToken: "rotated"), renewed)
        XCTAssertEqual("grant_type=refresh_token", StubProtocol.seen[0].url.query)
        XCTAssertEqual("old", StubProtocol.seen[0].body["refresh_token"] as? String)

        answer(400, #"{"error_code":"refresh_token_not_found"}"#)
        let rejected = await client().refresh("old")
        XCTAssertEqual(.invalidCredentials, rejected)
        XCTAssertFalse(rejected.isRetryable)

        StubProtocol.answer = { _ in throw URLError(.networkConnectionLost) }
        let offline = await client().refresh("old")
        XCTAssertTrue(offline.isRetryable, "a stored session must survive a connectivity loss")
    }

    func testSignOutRevokesOnlyTheLocalSessionWithTheBearerToken() async {
        answer(204, "")
        await client().signOut(accessToken: "jwt")
        let request = StubProtocol.seen[0]
        XCTAssertEqual("/auth/v1/logout", request.url.path)
        XCTAssertEqual("scope=local", request.url.query)
        XCTAssertEqual("Bearer jwt", request.headers["Authorization"])
    }

    // MARK: Password reset

    func testRecoverSendsOnlyThePKCEChallengeAndNeverRevealsWhetherTheAddressExists() async {
        let pair = PKCEPair.create()
        XCTAssertNotNil(pair)
        let result = await client().recover(email: "a@example.test", redirectTo: "niknolig://auth/recovery",
                                            challenge: pair!.challenge)
        XCTAssertEqual(.recoverySent, result)
        let body = StubProtocol.seen[0].body
        XCTAssertEqual(pair!.challenge, body["code_challenge"] as? String)
        XCTAssertEqual("s256", body["code_challenge_method"] as? String)
        XCTAssertFalse(String(describing: body).contains(pair!.verifier))
    }

    func testExchangeRedeemsTheCodeWithTheVerifierAndNeverReportsAWrongPassword() async {
        answer(200, #"{"access_token":"jwt","refresh_token":"r"}"#)
        let ok = await client().exchange(code: "code-1", verifier: "verifier-1")
        XCTAssertEqual(.success(accessToken: "jwt", refreshToken: "r"), ok)
        XCTAssertEqual("grant_type=pkce", StubProtocol.seen[0].url.query)
        XCTAssertEqual("verifier-1", StubProtocol.seen[0].body["code_verifier"] as? String)

        answer(400, #"{"error_code":"bad_code_verifier"}"#)
        let mismatch = await client().exchange(code: "code-1", verifier: "other")
        XCTAssertEqual(.verifierMismatch, mismatch)
        answer(400, #"{"error_code":"invalid_credentials"}"#)
        let generic = await client().exchange(code: "code-1", verifier: "other")
        XCTAssertEqual(.failed, generic)
    }

    func testChangePasswordIsAnAuthenticatedPutAndReportsTheSamePassword() async {
        let changed = await client().changePassword(accessToken: "jwt", newPassword: "new-secret-123")
        XCTAssertEqual(.passwordChanged, changed)
        XCTAssertEqual("PUT", StubProtocol.seen[0].method)
        XCTAssertEqual("/auth/v1/user", StubProtocol.seen[0].url.path)
        XCTAssertEqual("Bearer jwt", StubProtocol.seen[0].headers["Authorization"])
        answer(422, #"{"error_code":"same_password"}"#)
        let same = await client().changePassword(accessToken: "jwt", newPassword: "new-secret-123")
        XCTAssertEqual(.samePassword, same)
    }

    func testPKCEChallengeMatchesTheRFC7636Vector() {
        XCTAssertEqual("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
                       PKCEPair.challenge(for: "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"))
    }

    func testRecoveryAndConfirmationLinksYieldACodeOrADistinctError() {
        let scheme = "com.niknolig.app"
        func parse(_ value: String) -> AccountLink? { AccountLink.parse(URL(string: value)!, scheme: scheme) }
        XCTAssertEqual(.recovery(code: "abc"), parse("com.niknolig.app://auth/recovery?code=abc"))
        XCTAssertEqual(.confirmed, parse("com.niknolig.app://auth/confirmed"))
        XCTAssertEqual(.expired, parse("com.niknolig.app://auth/recovery#error_code=otp_expired"))
        XCTAssertEqual(.invalid, parse("com.niknolig.app://auth/recovery?error=access_denied"))
        XCTAssertEqual(.invalid, parse("com.niknolig.app://auth/recovery"))
        XCTAssertEqual(.invalid, parse("com.niknolig.app://auth/other"))
        XCTAssertNil(parse("com.niknolig.defense://auth/recovery?code=abc"), "links of the other app are ignored")
        XCTAssertNil(parse("https://auth/recovery?code=abc"))
    }

    func testConfirmationRedirectIsAnHTTPSPageOnTheBackendOrigin() {
        XCTAssertEqual("https://api.example.test/account/confirmed",
                       AccountRedirect.confirmation(origin: URL(string: "https://API.example.test")))
        XCTAssertNil(AccountRedirect.confirmation(origin: URL(string: "http://api.example.test")))
        XCTAssertNil(AccountRedirect.confirmation(origin: nil))
    }
}
