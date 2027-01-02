import Foundation
import XCTest
@testable import AccountAuth

/// Runs against the real Keychain of the test host with unique, throw-away service names.
final class AccountCredentialsStoreTests: XCTestCase {
    private func store(_ name: String = UUID().uuidString) -> AccountCredentialsStore {
        let store = AccountCredentialsStore(bundleIdentifier: "test.niknolig.\(name)")
        addTeardownBlock { store.clearAll() }
        return store
    }

    func testRefreshTokenRoundTripsAndIsReplacedInPlace() {
        let store = store()
        XCTAssertNil(store.refreshToken)
        XCTAssertTrue(store.saveRefreshToken("refresh-1"))
        XCTAssertEqual("refresh-1", store.refreshToken)
        XCTAssertTrue(store.saveRefreshToken("refresh-2"))
        XCTAssertEqual("refresh-2", store.refreshToken)
    }

    func testClearAllRemovesEveryCredentialOfTheApp() {
        let store = store()
        XCTAssertTrue(store.saveRefreshToken("refresh-1"))
        XCTAssertTrue(store.saveVerifier("verifier-1"))
        XCTAssertTrue(store.stageVerifier("verifier-2"))

        XCTAssertTrue(store.clearAll())

        XCTAssertNil(store.refreshToken)
        XCTAssertNil(store.loadVerifier())
        XCTAssertNil(store.loadVerifier(staged: true))
        store.clearAll()
    }

    func testTwoAppsNeverSeeOrDeleteEachOthersCredentials() {
        let niknolig = store("com.niknolig.app.\(UUID().uuidString)")
        let defense = store("com.niknolig.defense.\(UUID().uuidString)")
        XCTAssertTrue(niknolig.saveRefreshToken("niknolig-refresh"))
        XCTAssertTrue(defense.saveRefreshToken("defense-refresh"))
        XCTAssertTrue(defense.saveVerifier("defense-verifier"))

        niknolig.clearAll()

        XCTAssertNil(niknolig.refreshToken)
        XCTAssertEqual("defense-refresh", defense.refreshToken)
        XCTAssertEqual("defense-verifier", defense.loadVerifier())
    }

    func testStoredSessionStaysOutOfTheOtherAppsServiceName() {
        let store = store()
        XCTAssertTrue(store.saveRefreshToken("refresh-1"))
        let other = AccountKeychain(service: "test.niknolig.other.account")
        XCTAssertNil(other.load("refresh_token"))
    }

    func testPendingDeletionAndRevocationCanSurviveRestartAndBeCleared() {
        let store = store()
        XCTAssertTrue(store.savePendingDeletionAuthorization("deletion-token"))
        XCTAssertEqual("deletion-token", store.pendingDeletionAuthorization)
        XCTAssertTrue(store.savePendingSessionRevocation("revocation-token"))
        XCTAssertEqual("revocation-token", store.pendingSessionRevocation)

        XCTAssertTrue(store.clearPendingDeletionAuthorization())
        XCTAssertTrue(store.clearPendingSessionRevocation())
        XCTAssertNil(store.pendingDeletionAuthorization)
        XCTAssertNil(store.pendingSessionRevocation)
    }

    func testVerifierExpiresAndIsRemovedWhenRead() {
        let store = store()
        let issued = Date(timeIntervalSince1970: 1_000_000)
        XCTAssertTrue(store.saveVerifier("verifier-1", now: issued))
        XCTAssertEqual("verifier-1", store.loadVerifier(now: issued.addingTimeInterval(3_600)))
        XCTAssertNil(store.loadVerifier(now: issued.addingTimeInterval(3_601)))
        XCTAssertNil(store.loadVerifier(now: issued))
    }
}
