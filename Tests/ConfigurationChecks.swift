import Foundation

@main
struct ConfigurationChecks {
    static func main() throws {
        var config = SearchConfiguration()
        config.query = "人物名"
        let defaults = try config.arguments()
        let defaultDirectory = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Pictures/人物名").path
        assert(config.parentDirectory == "~/Pictures")
        assert(defaults == ["--mode", "person", "人物名", "--engine", "duckduckgo", "--duckduckgo-safesearch", "moderate", "--min-size", "500", "--count", "-1", "--max-candidates", "50", "--page-images", "30", "--sibling-pages", "1", "--related-pages", "1", "--dest", defaultDirectory])
        config.query = " 人物名 "
        let spacedArguments = try config.arguments()
        assert(spacedArguments[2] == " 人物名 ")
        config.mode = .general
        config.query = "京都の紅葉 $(literal)"
        config.openPreview = false
        let arguments = try config.arguments(destination: "/tmp/space in path")
        assert(arguments.contains("京都の紅葉 $(literal)"))
        assert(arguments.contains("/tmp/space in path"))
        assert(arguments.last == "--no-preview")
        for query in ["", "..", "a/b", "a\\b", "a\nb"] {
            config.query = query
            do { _ = try config.arguments(); fatalError("Invalid query was accepted") } catch {}
        }
        config.query = "猫"
        config.count = 0
        do { _ = try config.arguments(); fatalError("Invalid limit was accepted") } catch {}
        config.count = -1
        config.pageImages = -2
        do { _ = try config.arguments(); fatalError("Invalid discovery limit was accepted") } catch {}
        config.pageImages = -1
        _ = try config.arguments()
        for value in [0, -2] {
            config.relatedPages = value
            do { _ = try config.arguments(); fatalError("Invalid related page count was accepted") } catch {}
        }
        config.relatedPages = -1
        let unlimitedRelated = try config.arguments()
        assert(unlimitedRelated[unlimitedRelated.firstIndex(of: "--related-pages")! + 1] == "-1")
        config.relatedPages = 1
        let olderDiscovery = try JSONDecoder().decode(SearchConfiguration.self, from: Data(#"{"siblingPages": 2}"#.utf8))
        assert(olderDiscovery.siblingPages == 2 && olderDiscovery.relatedPages == 1)
        for oldEngine in ["both", "google", "duckduckgo", "unknown"] {
            let decoded = try JSONDecoder().decode(SearchConfiguration.self, from: Data("{\"engine\":\"\(oldEngine)\"}".utf8))
            assert(decoded.engine == "duckduckgo")
            let args = try { var c = decoded; c.query = "test"; return try c.arguments() }()
            assert(args[args.firstIndex(of: "--engine")! + 1] == "duckduckgo")
        }
        // Saved filter values win over defaults; the source remains DuckDuckGo.
        let savedEarlierDefaults = try JSONDecoder().decode(SearchConfiguration.self, from: Data(#"{"safeSearch":"off","maximumCandidates":80,"siblingPages":3}"#.utf8))
        assert(savedEarlierDefaults.safeSearch == "off" && savedEarlierDefaults.maximumCandidates == 80 && savedEarlierDefaults.siblingPages == 3)
        assert(olderDiscovery.safeSearch == "moderate" && olderDiscovery.maximumCandidates == 50)
        config.parentDirectory = "/tmp/parent with spaces"
        let setup = try SearchSetup(configuration: config)
        assert(setup.initialDestination == "/tmp/parent with spaces/猫")
        let customArguments = try config.arguments(destination: "/tmp/one run only")
        assert(customArguments.contains("/tmp/one run only"))
        let nextSetup = try SearchSetup(configuration: config)
        assert(nextSetup.initialDestination == setup.initialDestination)
        config.query = "犬 $(literal)"
        let nextQuery = try config.defaultDestination()
        assert(nextQuery.path == "/tmp/parent with spaces/犬 $(literal)")
        assert(setup.configuration.query == "猫")
        assert(!FileManager.default.fileExists(atPath: nextQuery.path))
        for invalidPath in ["", "relative/path", "/tmp/invalid\npath"] {
            do { _ = try config.arguments(destination: invalidPath); fatalError("Invalid destination was accepted") } catch {}
        }
        config.parentDirectory = "relative"
        do { _ = try config.defaultDestination(); fatalError("Invalid parent was accepted") } catch {}
        config.parentDirectory = "~/Pictures"
        let roundtrip = try JSONDecoder().decode(SearchConfiguration.self, from: JSONEncoder().encode(config))
        assert(roundtrip.parentDirectory == config.parentDirectory)
        let legacy = #"{"query":"旧設定","engine":"duckduckgo","minimumSize":800,"count":10,"destination":"/tmp/previous-target","openPreview":false,"pythonPath":"/tmp/custom-python"}"#
        let migrated = try JSONDecoder().decode(SearchConfiguration.self, from: Data(legacy.utf8))
        assert(migrated.parentDirectory == "~/Pictures")
        assert(migrated.query == "旧設定" && migrated.engine == "duckduckgo")
        assert(migrated.minimumSize == 800 && migrated.count == 10 && !migrated.openPreview)
        assert(migrated.pythonPath == "/tmp/custom-python")
        let migratedDirectory = try migrated.defaultDestination()
        assert(migratedDirectory.lastPathComponent == "旧設定")
        assert(migratedDirectory.deletingLastPathComponent().lastPathComponent == "Pictures")
        let wire = #"{"event":"review","id":"abc","image_path":"/tmp/写真.png","comparison_path":null,"authentication":false,"question":"確認","page_url":"https://example.com"}"#
        let event = try JSONDecoder().decode(EngineEvent.self, from: Data(wire.utf8))
        assert(event.id == "abc" && event.imagePath == "/tmp/写真.png" && event.comparisonPath == nil)
        let compared = #"{"event":"review","id":"r2","image_path":"/tmp/候補.png","comparison_path":"/tmp/比較.png","candidate_width":1200,"candidate_height":1600,"matches":[{"label":"EXISTING 1","kind":"existing","path":"/tmp/既存.png","width":600,"height":800,"replaceable":true},{"label":"EXCLUDED 1","kind":"excluded","path":"/tmp/除外.png","width":600,"height":800,"replaceable":false}]}"#
        let review = try JSONDecoder().decode(EngineEvent.self, from: Data(compared.utf8))
        assert(review.candidateWidth == 1200 && review.candidateHeight == 1600)
        assert(review.matches?.map(\.label) == ["EXISTING 1", "EXCLUDED 1"])
        assert(review.matches?.filter(\.replaceable).map(\.path) == ["/tmp/既存.png"])
        let trash = try JSONDecoder().decode(EngineEvent.self, from: Data(#"{"event":"trash","id":"t1","paths":["/tmp/既存.png"]}"#.utf8))
        assert(trash.event == "trash" && trash.paths == ["/tmp/既存.png"])
        let report = #"{"event":"finished","exit_code":0,"report":{"complete":true,"saved_count":2,"output":"/tmp/保存","search_errors":{},"preview_error":null,"interruption":null}}"#
        let finished = try JSONDecoder().decode(EngineEvent.self, from: Data(report.utf8))
        assert(finished.report?.savedCount == 2 && finished.report?.complete == true)
        let progressWire = #"{"event":"progress","engine":"google","state":"searching","checked":32,"limit":80,"related":5}"#
        let progressEvent = try JSONDecoder().decode(EngineEvent.self, from: Data(progressWire.utf8))
        assert(progressEvent.engine == "google" && progressEvent.state == "searching")
        assert(progressEvent.checked == 32 && progressEvent.limit == 80 && progressEvent.related == 5)
        let searching = SearchProgress(engine: "google", state: "searching", checked: 32, limit: 80, related: 5)
        assert(abs(searching.fraction - 0.4) < 0.0001 && searching.detail != nil)
        assert(SearchProgress(engine: "duckduckgo", state: "done", checked: 12, limit: 80, related: 0).fraction == 1)
        assert(SearchProgress(engine: "google", state: "preparing", checked: 0, limit: 0, related: 0).fraction == 0)
        assert(SearchProgress(engine: "google", state: "searching", checked: 90, limit: 80, related: 0).fraction == 1)
        let skippedWire = #"{"event":"progress","engine":"duckduckgo","state":"searching","checked":12,"limit":80,"related":0,"skipped":35}"#
        let skippedEvent = try JSONDecoder().decode(EngineEvent.self, from: Data(skippedWire.utf8))
        assert(skippedEvent.skipped == 35)
        assert(SearchProgress(engine: "google", state: "searching", checked: 12, limit: 80, related: 0, skipped: 35).summary
               != SearchProgress(engine: "google", state: "searching", checked: 12, limit: 80, related: 0).summary)
        print("Swift configuration and wire checks passed")
    }
}
