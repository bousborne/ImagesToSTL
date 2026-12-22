import Foundation
import RealityKit

@main
struct Capture {
    static func emit(_ event: [String: Any]) {
        if var data = try? JSONSerialization.data(withJSONObject: event) {
            data.append(0x0A)
            FileHandle.standardOutput.write(data)
        }
    }

    static func main() async {
        guard PhotogrammetrySession.isSupported else {
            emit(["error": "This Mac does not support RealityKit Object Capture."])
            exit(1)
        }
        let args = CommandLine.arguments
        if args.count == 2 && args[1] == "--check" { return }
        guard args.count == 3 else {
            emit(["error": "Usage: capture PHOTO_DIRECTORY OUTPUT.usdz"])
            exit(2)
        }

        do {
            let input = URL(fileURLWithPath: args[1], isDirectory: true)
            let output = URL(fileURLWithPath: args[2])
            var configuration = PhotogrammetrySession.Configuration()
            configuration.featureSensitivity = .high
            let session = try PhotogrammetrySession(input: input, configuration: configuration)
            try session.process(requests: [.modelFile(url: output, detail: .medium)])
            var skipped = Set<Int>()
            for try await event in session.outputs {
                switch event {
                case .inputComplete:
                    emit(["stage": "Finding matching features", "fraction": 0.06])
                case .requestProgress(_, let fraction):
                    emit(["stage": "Reconstructing the surface", "fraction": 0.08 + 0.82 * fraction])
                case .invalidSample(let id, _), .skippedSample(let id):
                    skipped.insert(id)
                case .requestError(_, let error):
                    throw error
                case .processingCancelled:
                    emit(["error": "Reconstruction was cancelled."])
                    exit(1)
                case .processingComplete:
                    guard FileManager.default.fileExists(atPath: output.path) else {
                        emit(["error": "Object Capture did not produce a model."])
                        exit(1)
                    }
                    emit(["skipped": skipped.count, "fraction": 0.91, "stage": "Preparing the mesh"])
                    return
                default:
                    break
                }
            }
            emit(["error": "Object Capture stopped before producing a model."])
            exit(1)
        } catch {
            emit(["error": error.localizedDescription])
            exit(1)
        }
    }
}
