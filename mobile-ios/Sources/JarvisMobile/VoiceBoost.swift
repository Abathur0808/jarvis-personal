import Foundation

// Output-only gain. Keep the PCM peak below full scale; the microphone and
// VPIO echo cancellation reference are not bypassed.
enum VoiceBoost {
    static func sample(_ original: Float) -> Float {
        guard original.isFinite else { return 0 }
        let boosted = original * 2.8183829 // +9 dB total; +6 dB over previous Live
        let magnitude = abs(boosted)
        let knee: Float = 0.65
        let ceiling: Float = 0.97
        let headroom = ceiling - knee
        let limited = magnitude <= knee
            ? magnitude
            : knee + headroom * tanh((magnitude - knee) / headroom)
        return boosted < 0 ? -limited : limited
    }

    // Classic playback uses AVAudioPlayer, whose volume cannot exceed 1.
    // Apply the same gain to validated PCM16 WAV data; leave other formats
    // untouched. No re-encoding or changes to the cloud API.
    static func wav(_ data: Data) -> Data {
        guard data.count >= 44, data.count <= 5 * 1024 * 1024 else { return data }
        var result = data
        let changed = result.withUnsafeMutableBytes { (raw: UnsafeMutableRawBufferPointer) -> Bool in
            let b = raw.bindMemory(to: UInt8.self)
            func tag(_ offset: Int, _ value: String) -> Bool {
                guard offset >= 0, offset + 4 <= b.count else { return false }
                return b[offset..<(offset+4)].elementsEqual(value.utf8)
            }
            func u16(_ i: Int) -> Int { Int(b[i]) | (Int(b[i+1]) << 8) }
            func u32(_ i: Int) -> Int { u16(i) | (u16(i+2) << 16) }
            guard tag(0,"RIFF"),tag(8,"WAVE"),u32(4) == b.count - 8 else { return false }
            var offset = 12
            var formatOK = false
            var payload: Range<Int>?
            while offset + 8 <= b.count {
                let size = u32(offset+4)
                let start = offset+8
                guard size <= b.count-start else { return false }
                if tag(offset,"fmt ") {
                    guard size >= 16, u16(start) == 1,
                          (1...2).contains(u16(start+2)), u16(start+14) == 16,
                          u16(start+12) == u16(start+2)*2 else { return false }
                    formatOK = true
                } else if tag(offset,"data") {
                    guard payload == nil, size > 0, size % 2 == 0 else { return false }
                    payload = start..<(start+size)
                }
                offset = start+size+(size%2)
            }
            guard formatOK, let payload else { return false }
            for i in stride(from:payload.lowerBound,to:payload.upperBound,by:2) {
                let input = Int16(bitPattern:UInt16(u16(i)))
                let scaled = sample(Float(input)/32768)
                let output = UInt16(bitPattern:Int16((scaled*32767).rounded()))
                b[i] = UInt8(truncatingIfNeeded:output)
                b[i+1] = UInt8(truncatingIfNeeded:output >> 8)
            }
            return true
        }
        return changed ? result : data
    }
}
