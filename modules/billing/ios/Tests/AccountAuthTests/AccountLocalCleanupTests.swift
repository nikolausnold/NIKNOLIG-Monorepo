import Foundation
import XCTest
@testable import AccountAuth

final class AccountLocalCleanupTests: XCTestCase {
    private enum TestError: Error { case failed }

    func testFailedCleanupRemainsPendingAcrossInstancesAndCanBeRetried() throws {
        let suite = "AccountLocalCleanupTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let cleanup = AccountLocalCleanup(defaults: defaults)
        cleanup.markPending()

        XCTAssertThrowsError(try cleanup.retry { throw TestError.failed })
        let restarted = AccountLocalCleanup(defaults: defaults)
        XCTAssertTrue(restarted.isPending)
        var attempts = 0
        try restarted.retry { attempts += 1 }
        XCTAssertEqual(attempts, 1)
        XCTAssertFalse(cleanup.isPending)
        try cleanup.retry { attempts += 1 }
        XCTAssertEqual(attempts, 1)
    }

    func testQueueAndKeyFailuresArePropagatedAndBothAreAttempted() {
        for queueFails in [false, true] {
            for keyFails in [false, true] {
                var keyAttempted = false
                let operation = {
                    try AccountLocalCleanup.eraseSupportData(
                        eraseQueue: { if queueFails { throw TestError.failed } },
                        deleteKey: { keyAttempted = true; return !keyFails })
                }
                if queueFails || keyFails {
                    XCTAssertThrowsError(try operation())
                } else {
                    XCTAssertNoThrow(try operation())
                }
                XCTAssertTrue(keyAttempted)
            }
        }
    }
}
