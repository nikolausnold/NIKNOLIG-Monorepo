import Foundation
import XCTest
@testable import AccountAuth

/// Export and deletion against a stubbed URL protocol (no network, no real backend or account project).
final class AccountManagementTests: XCTestCase {
    override func setUp() {
        StubProtocol.seen = []
        StubProtocol.answer = { _ in (200, "{}") }
    }

    private func backend(_ origin: String? = "https://api.example.test") -> AccountBackendClient {
        AccountBackendClient(origin: origin.flatMap(URL.init(string:)), protocolClasses: [StubProtocol.self])
    }

    private func auth(origin: String = "https://project.example.test") -> AccountAuthClient {
        AccountAuthClient(origin: URL(string: origin), publicKey: "public-key", protocolClasses: [StubProtocol.self])
    }

    private func answer(_ status: Int, _ body: String = "{}") {
        StubProtocol.answer = { _ in (status, body) }
    }

    // MARK: Export

    func testExportIsAuthenticatedByTheAccountTokenOnly() async {
        answer(200, #"{"app":"niknolig","devices":[]}"#)
        let result = await backend().export(accessToken: "token-1")
        guard case .success(let data) = result else { return XCTFail("\(result)") }
        XCTAssertEqual("niknolig", ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any])?["app"] as? String)
        let request = StubProtocol.seen[0]
        XCTAssertEqual("GET", request.method)
        XCTAssertEqual("api.example.test", request.url.host)
        XCTAssertEqual("/v1/account/export", request.url.path)
        XCTAssertEqual("Bearer token-1", request.headers["Authorization"])
        XCTAssertNil(request.headers["apikey"])
    }

    func testExportRejectsAnAnswerThatIsNotAJSONObject() async {
        answer(200, "[1]")
        let result = await backend().export(accessToken: "token-1")
        XCTAssertEqual(.failed, result)
    }

    func testExportDocumentCarriesAppAccountAndBackendData() throws {
        let backendBody = Data(#"{"chat":{"conversations":[]}}"#.utf8)
        let data = try XCTUnwrap(AccountExport.document(
            app: "niknolig-defense", exportedAt: Date(timeIntervalSince1970: 0),
            account: ["id": "user-1", "email": "a@example.test"], backend: backendBody))
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual("niknolig-defense", object["app"] as? String)
        XCTAssertEqual("1970-01-01T00:00:00.000Z", object["exportedAt"] as? String)
        XCTAssertEqual("a@example.test", (object["account"] as? [String: Any])?["email"] as? String)
        XCTAssertNotNil((object["backend"] as? [String: Any])?["chat"])
        XCTAssertEqual("niknolig-defense-account-export.json", AccountExport.fileName(app: "niknolig-defense"))
        XCTAssertNil(AccountExport.document(app: "niknolig", exportedAt: Date(), account: [:], backend: Data("[]".utf8)))
    }

    // MARK: Deletion

    func testDeleteSendsTheExplicitConfirmationAndNeedsTheBackendsAnswer() async {
        answer(200, #"{"status":"deleted"}"#)
        let result = await backend().delete(accessToken: "token-1")
        XCTAssertEqual(.success(Data(#"{"status":"deleted"}"#.utf8)), result)
        let request = StubProtocol.seen[0]
        XCTAssertEqual("DELETE", request.method)
        XCTAssertEqual("/v1/account", request.url.path)
        XCTAssertEqual("Bearer token-1", request.headers["Authorization"])
        XCTAssertEqual("DELETE_ACCOUNT", request.body["confirm"] as? String)
    }

    func testDeleteIsNotReportedAsDoneWithoutTheDeletedStatus() async {
        for body in ["{}", #"{"status":"pending"}"#, "not json"] {
            answer(200, body)
            let result = await backend().delete(accessToken: "token-1")
            XCTAssertEqual(.failed, result, body)
        }
    }

    func testDeleteFailuresAreTyped() async {
        let cases: [(Int, String, AccountBackendResult)] = [
            (401, "{}", .unauthorized), (403, "{}", .unauthorized), (429, "{}", .rateLimited),
            (503, #"{"error":{"code":"ACCOUNT_DELETION_UNAVAILABLE"}}"#, .unavailable),
            (503, #"{"error":{"code":"SERVICE_UNAVAILABLE"}}"#, .serverError),
            (500, "{}", .serverError), (400, "{}", .failed), (404, "{}", .failed),
        ]
        for (status, body, expected) in cases {
            answer(status, body)
            let result = await backend().delete(accessToken: "token-1")
            XCTAssertEqual(expected, result, "\(status) \(body)")
        }
    }

    func testTransportFailuresAreTypedAndRetryableOnesAreDistinguishable() async {
        let cases: [(URLError.Code, AccountBackendResult)] = [
            (.timedOut, .timedOut), (.secureConnectionFailed, .tlsError), (.notConnectedToInternet, .networkError),
        ]
        for (code, expected) in cases {
            StubProtocol.answer = { _ in throw URLError(code) }
            let result = await backend().delete(accessToken: "token-1")
            XCTAssertEqual(expected, result, "\(code)")
        }
    }

    func testAnInsecureOrMissingOriginNeverSendsTheToken() async {
        for origin in [nil, "http://api.example.test", "https:///"] as [String?] {
            let exported = await backend(origin).export(accessToken: "token-1")
            let deleted = await backend(origin).delete(accessToken: "token-1")
            XCTAssertEqual(.notConfigured, exported, origin ?? "nil")
            XCTAssertEqual(.notConfigured, deleted, origin ?? "nil")
        }
        XCTAssertTrue(StubProtocol.seen.isEmpty)
    }

    func testEachAppTalksOnlyToItsOwnBackendAndAccountProject() async {
        let niknolig = AccountBackendClient(origin: URL(string: "https://api.niknolig.example.test"),
                                            protocolClasses: [StubProtocol.self])
        let defense = AccountBackendClient(origin: URL(string: "https://api.defense.example.test"),
                                           protocolClasses: [StubProtocol.self])
        answer(200, #"{"status":"deleted"}"#)
        _ = await niknolig.delete(accessToken: "niknolig-token")
        _ = await defense.delete(accessToken: "defense-token")
        XCTAssertEqual(["api.niknolig.example.test", "api.defense.example.test"], StubProtocol.seen.map { $0.url.host })
        XCTAssertEqual(["Bearer niknolig-token", "Bearer defense-token"],
                       StubProtocol.seen.map { $0.headers["Authorization"] })
    }

    // MARK: Account record

    func testUserRecordKeepsOnlyExportFieldsAndSendsNoBody() async {
        answer(200, #"{"id":"u1","email":"a@example.test","identities":[{"x":1}],"aud":"authenticated","app_metadata":{}}"#)
        let result = await auth().userRecord(accessToken: "token-1")
        guard case .record(let record) = result else { return XCTFail("\(result)") }
        XCTAssertEqual(Set(["id", "email", "app_metadata"]), Set(record.keys))
        let request = StubProtocol.seen[0]
        XCTAssertEqual("GET", request.method)
        XCTAssertEqual("/auth/v1/user", request.url.path)
        XCTAssertEqual("project.example.test", request.url.host)
        XCTAssertEqual("public-key", request.headers["apikey"])
        XCTAssertEqual("Bearer token-1", request.headers["Authorization"])
        XCTAssertTrue(request.body.isEmpty)
    }

    func testUserRecordFailuresAreTyped() async {
        answer(401, #"{"error_code":"bad_jwt"}"#)
        guard case .failure(let rejected) = await auth().userRecord(accessToken: "token-1") else { return XCTFail() }
        XCTAssertEqual(.invalidCredentials, rejected)
        answer(200, "[]")
        guard case .failure(let invalid) = await auth().userRecord(accessToken: "token-1") else { return XCTFail() }
        XCTAssertEqual(.invalidResponse, invalid)
        guard case .failure(let unconfigured) = await AccountAuthClient(origin: nil, publicKey: "").userRecord(accessToken: "t")
        else { return XCTFail() }
        XCTAssertEqual(.notConfigured, unconfigured)
    }
}
