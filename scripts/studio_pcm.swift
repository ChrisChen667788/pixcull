// Private, offline AVAudioEngine test bridge. Two independent source nodes.
// stdin and stdout each carry 20 ms of planar Int16 LE (reply, then utterance).
// Default manual rendering never accesses a microphone or the speaker output.
// --silent-io-5s requires explicit permission for a single five-second device run.
// No sample storage, speech model, playback of input, or access to input bytes.
import AVFoundation
import CoreAudio
import Foundation

// Property reads only. Do not request permission, start I/O or expose device identifiers.
func property<T>(_ device: AudioObjectID, _ selector: AudioObjectPropertySelector,
                 _ initial: T) -> T? {
    var address = AudioObjectPropertyAddress(mSelector: selector,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var value = initial
    var bytes = UInt32(MemoryLayout<T>.size)
    let result = withUnsafeMutableBytes(of: &value) { buffer in
        AudioObjectGetPropertyData(device, &address, 0, nil, &bytes, buffer.baseAddress!)
    }
    return result == noErr && bytes == MemoryLayout<T>.size ? value : nil
}

func deviceInfo(_ id: AudioObjectID) -> [String: Any] {
    let active = id != 0 && property(id, kAudioDevicePropertyDeviceIsAlive, UInt32(0)) == 1
    guard active else { return ["available": false] }
    let rate = property(id, kAudioDevicePropertyNominalSampleRate, Float64(0)) ?? 0
    let frames = property(id, kAudioDevicePropertyBufferFrameSize, UInt32(0)) ?? 0
    return ["available": true, "sampleRate": rate.isFinite ? rate : 0, "bufferFrames": frames]
}

if CommandLine.arguments.dropFirst().first == "--devices" {
    let system = AudioObjectID(kAudioObjectSystemObject)
    let input = property(system, kAudioHardwarePropertyDefaultInputDevice, AudioObjectID(0)) ?? 0
    let output = property(system, kAudioHardwarePropertyDefaultOutputDevice, AudioObjectID(0)) ?? 0
    let permission: String
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: permission = "authorized"
    case .notDetermined: permission = "not-determined"
    case .denied: permission = "denied"
    case .restricted: permission = "restricted"
    @unknown default: permission = "unknown"
    }
    let report: [String: Any] = [
        "scope": "default-device-properties", "microphone": permission,
        "input": deviceInfo(input), "output": deviceInfo(output),
        "captureStarted": false, "playbackStarted": false, "duplexVerified": false
    ]
    let data = try JSONSerialization.data(withJSONObject: report, options: [.sortedKeys])
    FileHandle.standardOutput.write(data)
    exit(0)
}

// Each lane counts callbacks on its own audio thread. The monotonic clock
// measures callback overlap, not acoustic latency or recognition quality.
final class TickCounter {
    private let gate = NSLock()
    private var first: UInt64 = 0
    private var last: UInt64 = 0
    private var gap: UInt64 = 0
    private var calls = 0
    private var frames = 0
    func tick(_ count: UInt32) {
        guard count > 0, gate.try() else { return }
        let now = DispatchTime.now().uptimeNanoseconds
        if calls == 0 { first = now } else { gap = max(gap, now - last) }
        last = now
        calls += 1
        frames += Int(count)
        gate.unlock()
    }
    func summary() -> (UInt64, UInt64, [String: Int]) {
        gate.lock()
        defer { gate.unlock() }
        return (first, last, [
            "callbacks": calls, "frames": frames,
            "spanMs": Int((last - first) / 1_000_000),
            "maxGapUs": Int(gap / 1_000)
        ])
    }
}

func silentIO() throws {
    // Refuse to request a new permission or fall back to a live audio session.
    guard AVCaptureDevice.authorizationStatus(for: .audio) == .authorized else { exit(3) }
    let graph = AVAudioEngine()
    let incoming = TickCounter()
    let outgoing = TickCounter()
    let mic = graph.inputNode
    let micFormat = mic.outputFormat(forBus: 0)
    let renderFormat = graph.outputNode.inputFormat(forBus: 0)
    guard micFormat.channelCount > 0, renderFormat.channelCount > 0,
          micFormat.sampleRate > 0, renderFormat.sampleRate > 0 else { exit(4) }
    // Ignore the entire input AudioBufferList. There is no edge to the mixer.
    let sink = AVAudioSinkNode { _, count, _ in
        incoming.tick(count)
        return noErr
    }
    let silence = AVAudioSourceNode(format: renderFormat) { isSilent, _, count, buffers in
        for buffer in UnsafeMutableAudioBufferListPointer(buffers) {
            guard let dest = buffer.mData else { return kAudio_ParamError }
            memset(dest, 0, Int(buffer.mDataByteSize))
        }
        isSilent.pointee = true
        outgoing.tick(count)
        return noErr
    }
    graph.attach(sink)
    graph.attach(silence)
    graph.connect(mic, to: sink, format: micFormat)
    graph.connect(silence, to: graph.mainMixerNode, format: renderFormat)
    graph.prepare()
    let begin = DispatchTime.now()
    do {
        try graph.start()
        _ = DispatchSemaphore(value: 0).wait(timeout: begin + .seconds(5))
    } catch {
        graph.stop()
        throw error
    }
    graph.stop()
    let elapsed = (DispatchTime.now().uptimeNanoseconds - begin.uptimeNanoseconds) / 1_000_000
    let a = incoming.summary()
    let b = outgoing.summary()
    let left = max(a.0, b.0)
    let right = min(a.1, b.1)
    let overlap = Int((right > left ? right - left : 0) / 1_000_000)
    let report: [String: Any] = [
        "scope": "device-callbacks-only", "requestedMs": 5000, "elapsedMs": Int(elapsed),
        "input": a.2, "output": b.2, "overlapMs": overlap,
        "inputHz": micFormat.sampleRate, "outputHz": renderFormat.sampleRate,
        "outputSilent": true, "speechModel": false, "samplesRead": false
    ]
    let data = try JSONSerialization.data(withJSONObject: report, options: [.sortedKeys])
    FileHandle.standardOutput.write(data)
    if overlap == 0 { exit(5) }
}

if CommandLine.arguments.count == 2 && CommandLine.arguments[1] == "--silent-io-5s" {
    do { try silentIO() } catch { exit(6) }
    exit(0)
}
guard CommandLine.arguments.count == 1 else { exit(2) }

let frames = 320
let packetBytes = frames * 4
let format = AVAudioFormat(standardFormatWithSampleRate: 16000, channels: 2)!
let engine = AVAudioEngine()

final class Lane {
    let samples = UnsafeMutablePointer<Float>.allocate(capacity: frames)
    let channel: Int
    init(_ channel: Int) {
        self.channel = channel
        samples.initialize(repeating: 0, count: frames)
    }
    deinit { samples.deallocate() }

    func source() -> AVAudioSourceNode {
        AVAudioSourceNode(format: format) { [self] _, _, count, list in
            let buffers = UnsafeMutableAudioBufferListPointer(list)
            guard buffers.count == 2, count == frames else { return kAudio_ParamError }
            for n in 0..<2 {
                guard let target = buffers[n].mData else { return kAudio_ParamError }
                let out = target.assumingMemoryBound(to: Float.self)
                if n == self.channel { out.update(from: self.samples, count: frames) }
                else { out.update(repeating: 0, count: frames) }
            }
            return noErr
        }
    }
}

let lanes = [Lane(0), Lane(1)]
let mixer = engine.mainMixerNode
for lane in lanes {
    let node = lane.source()
    engine.attach(node)
    engine.connect(node, to: mixer, format: format)
}
let block = AVAudioFrameCount(frames)
try engine.enableManualRenderingMode(.offline, format: format, maximumFrameCount: block)
let result = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: block)!
try engine.start()
defer { engine.stop() }
let input = FileHandle.standardInput
while true {
    var bytes = Data()
    while bytes.count < packetBytes {
        let part = input.readData(ofLength: packetBytes - bytes.count)
        if part.isEmpty {
            if !bytes.isEmpty { exit(2) }
            break
        }
        bytes.append(part)
    }
    if bytes.isEmpty { break }
    bytes.withUnsafeBytes { raw in
        for n in 0..<2 {
            for i in 0..<frames {
                let offset = 2 * (frames * n + i)
                let v = raw.loadUnaligned(fromByteOffset: offset, as: Int16.self)
                lanes[n].samples[i] = Float(Int16(littleEndian: v)) / 32768
            }
        }
    }
    guard try engine.renderOffline(block, to: result) == .success,
          result.frameLength == block, let output = result.floatChannelData else { exit(3) }
    var packet = [Int16]()
    packet.reserveCapacity(2 * frames)
    for n in 0..<2 {
        for i in 0..<frames {
            packet.append(Int16(clamping: Int((output[n][i] * 32768).rounded())).littleEndian)
        }
    }
    try FileHandle.standardOutput.write(contentsOf: packet.withUnsafeBytes { Data($0) })
}
