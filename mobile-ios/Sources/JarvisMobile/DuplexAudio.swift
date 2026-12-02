import Foundation
@preconcurrency import AVFoundation

// MARK III: experimental foreground duplex engine. Both input and output
// share the same voice-processing I/O graph so Apple can cancel speaker echo.
@MainActor
final class DuplexAudio {
    private var engine: AVAudioEngine?
    private var player: AVAudioPlayerNode?
    private var ownsSession = false
    private var configurationObserver:NSObjectProtocol?
    private var configurationChanges = 0
    private var receivedFrames = 0
    private var restarts = 0
    private var inputFormat:AVAudioFormat?
    private var inputTap = false
    private var outputTap = false
    private var generation = 0
    private var playbackGeneration = 0
    private var rate: Double = 0
    private var preRoll = Data()
    private var utterance = Data()
    private var voicedSeconds = 0.0
    private var silentSeconds = 0.0
    private var speechSeconds = 0.0
    private var noiseFloor = -55.0
    private var bargeWindow = 0.0
    private var bargeVoiced = 0.0
    private var bargeHarmonic = 0.0
    private var listenHarmonic = 0.0
    private var bargeGap = 0.0
    private var bargeMinDB = 0.0
    private var bargeMaxDB = -120.0
    private var playbackFloor = -55.0
    private var ready: Data?
    private var capturing = false
    private var responding = false
    private var heardVoice = false
    private var playing = false
    private(set) var interrupted = false
    var signal: ((String, Double) -> Void)?
    var onBargeIn: (() -> Void)?
    var isPlaying: Bool { playing }
    var isRunning: Bool { engine?.isRunning == true }
    var inUtterance: Bool { heardVoice && capturing }
    private let outputRate = 44100.0

    var diagnostic:String {
        let session = AVAudioSession.sharedInstance()
        let inputs = session.currentRoute.inputs.map { $0.portType.rawValue }.joined(separator:",")
        let outputs = session.currentRoute.outputs.map { $0.portType.rawValue }.joined(separator:",")
        return "motor=\(isRunning ? "activo" : "detenido"), entrada=\(inputs), salida=\(outputs), Hz=\(Int(session.sampleRate)), frames=\(receivedFrames), cambios=\(configurationChanges), reinicios=\(restarts), entradaHz=\(Int(rate))"
    }

    func start() async throws {
        stop()
        let allowed = await AVAudioApplication.requestRecordPermission()
        guard allowed else { throw MobileError("Permiso de micrófono no concedido.") }
        try Task.checkCancellation()
        do {
            try await buildGraph()
            guard let e = engine else { throw MobileError("Motor Live inexistente.") }
            var lastFailure = ""
            // Reuse the VPIO instance: recreating it repeatedly triggers
            // the same route change. Retry only after the engine stops.
            for attempt in 1...6 {
                try Task.checkCancellation()
                do {
                    if !e.isRunning {
                        if attempt > 1 {
                            restarts += 1
                            try refreshInputTap(e)
                        }
                        e.prepare()
                        try e.start()
                    }
                    let before = receivedFrames
                    let deadline = ProcessInfo.processInfo.systemUptime + 1.5
                    while e.isRunning && receivedFrames == before && ProcessInfo.processInfo.systemUptime < deadline {
                        try await Task.sleep(for:.milliseconds(40))
                    }
                    try await Task.sleep(for:.milliseconds(180))
                    if e.isRunning && receivedFrames > before {
                        listen()
                        print("[JARVIS-LIVE] listo: \(diagnostic)")
                        return
                    }
                    lastFailure = diagnostic
                    // A running engine without samples also needs recovery.
                    if e.isRunning { e.stop() }
                } catch {
                    try Task.checkCancellation()
                    lastFailure = error.localizedDescription + " · " + diagnostic
                }
                print("[JARVIS-LIVE] arranque \(attempt)/6: \(lastFailure)")
                if attempt < 6 { try await Task.sleep(for:.milliseconds(150)) }
            }
            throw MobileError("Live no pudo reanudar el mismo motor: "+lastFailure)
        } catch {
            stop()
            throw error
        }
    }

    private func buildGraph() async throws {
        let session = AVAudioSession.sharedInstance()
        do {
            // Establish the audio session before constructing the I/O graph.
            try session.setCategory(.playAndRecord, mode:.voiceChat, options:[.defaultToSpeaker,.allowBluetooth])
            try session.setPreferredIOBufferDuration(0.02)
            try session.setActive(true)
            ownsSession = true
            try await Task.sleep(for:.milliseconds(200))
            try Task.checkCancellation()
            let e = AVAudioEngine()
            let p = AVAudioPlayerNode()
            engine = e
            player = p
            receivedFrames = 0
            configurationChanges = 0
            restarts = 0
            let epoch = generation
            configurationObserver = NotificationCenter.default.addObserver(forName:.AVAudioEngineConfigurationChange,object:e,queue:nil) { [weak self] _ in
                Task { @MainActor [weak self] in
                    guard let self,self.generation == epoch else { return }
                    self.configurationChanges += 1
                    print("[JARVIS-LIVE] configuración: \(self.diagnostic)")
                }
            }
            let input = e.inputNode
            _ = e.outputNode
            try input.setVoiceProcessingEnabled(true)
            try await Task.sleep(for:.milliseconds(200))
            try Task.checkCancellation()
            guard input.isVoiceProcessingEnabled else { throw MobileError("AEC de iOS no disponible.") }
            // Let the VPIO hardware format become valid before installing taps.
            let formatDeadline = ProcessInfo.processInfo.systemUptime + 0.8
            while (input.outputFormat(forBus:0).sampleRate == 0 || input.outputFormat(forBus:0).channelCount == 0) && ProcessInfo.processInfo.systemUptime < formatDeadline {
                try await Task.sleep(for:.milliseconds(50))
            }
            guard let out = AVAudioFormat(standardFormatWithSampleRate:outputRate,channels:1) else {
                throw MobileError("Formato de salida no disponible.")
            }
            e.attach(p)
            e.connect(p,to:e.mainMixerNode,format:out)
            try refreshInputTap(e)
            p.installTap(onBus:0,bufferSize:1024,format:nil) { @Sendable [weak self] buffer,_ in
                guard let channel = buffer.floatChannelData?[0],buffer.frameLength > 0 else { return }
                let n = Int(buffer.frameLength)
                var sum = 0.0
                for i in 0..<n { let x = Double(channel[i]);sum += x*x }
                let level = max(0,min(1,(20*log10(max(0.000001,sqrt(sum/Double(n))))+55)/55))
                Task { @MainActor [weak self] in
                    guard let self,self.generation == epoch,self.playing else { return }
                    self.signal?("speaking",level)
                }
            }
            outputTap = true
            try Task.checkCancellation()
        } catch { throw error }
    }

    private func refreshInputTap(_ e:AVAudioEngine) throws {
        let input = e.inputNode
        let fmt = input.outputFormat(forBus:0)
        guard fmt.sampleRate >= 8000,fmt.sampleRate <= 96000,
              fmt.channelCount > 0,fmt.commonFormat == .pcmFormatFloat32,
              !fmt.isInterleaved else { throw MobileError("Formato de micrófono Live no válido.") }
        if inputTap,let inputFormat,inputFormat.isEqual(fmt) { return }
        if inputTap { input.removeTap(onBus:0);inputTap = false }
        rate = fmt.sampleRate
        inputFormat = fmt
        let epoch = generation
        input.installTap(onBus:0,bufferSize:960,format:nil) { @Sendable [weak self] buffer,_ in
            guard let channel = buffer.floatChannelData?[0] else { return }
            let n = Int(buffer.frameLength)
            guard n > 0, n <= 16384 else { return }
            var pcm = Data(capacity:n*2)
            var sum = 0.0
            var rawSum = 0.0
            var low: Double = Double(channel[0].isFinite ? channel[0] : 0)
            let alpha = exp(-2.0 * Double.pi * 150.0 / buffer.format.sampleRate)
            let step = max(1,Int(buffer.format.sampleRate / 4000))
            var speechBand = [Double]()
            speechBand.reserveCapacity(n/step+1)
            var crossings = 0
            var previous: Float = 0
            for i in 0..<n {
                let raw = channel[i].isFinite ? max(-1,min(1,channel[i])) : 0
                let sample = Double(raw)
                rawSum += sample*sample
                low = alpha*low + (1-alpha)*sample
                let x = Float(max(-1,min(1,sample-low)))
                sum += Double(x)*Double(x)
                if i > 0 && (x >= 0) != (previous >= 0) { crossings += 1 }
                previous = x
                if i % step == 0 { speechBand.append(Double(x)) }
                // Filter the actual upload as well as the detector.
                var v = Int16(x * 32767).littleEndian
                withUnsafeBytes(of:&v) { pcm.append(contentsOf:$0) }
            }
            let db = 20*log10(max(0.000001,sqrt(sum/Double(n))))
            let packet = pcm
            let frames = n
            let crossingRate = Double(crossings) * buffer.format.sampleRate / Double(n)
            let bandRatio = sum / max(rawSum,0.0000001)
            // Coarse normalized pitch autocorrelation: cheap, local evidence
            // of voiced speech. Wind generally lacks a stable pitch period.
            let sr = buffer.format.sampleRate / Double(step)
            var harmonic = 0.0
            let minLag = max(1,Int(sr/350))
            let maxLag = min(speechBand.count/2,Int(sr/75))
            if minLag <= maxLag && db > -50 && bandRatio >= 0.12 {
                for lag in minLag...maxLag {
                    var product = 0.0, left = 0.0, right = 0.0
                    for k in lag..<speechBand.count {
                        let a = speechBand[k], b = speechBand[k-lag]
                        product += a*b;left += a*a;right += b*b
                    }
                    harmonic = max(harmonic,product/sqrt(max(0.000000001,left*right)))
                }
            }
            let pitchConfidence = harmonic
            Task { @MainActor [weak self] in
                guard let self,self.generation == epoch else { return }
                self.receivedFrames += frames
                self.ingest(packet,frames:frames,db:db,crossingRate:crossingRate,bandRatio:bandRatio,pitch:pitchConfidence)
            }
        }
        inputTap = true
    }

    private func resetBarge() {
        bargeWindow = 0; bargeVoiced = 0; bargeGap = 0; bargeHarmonic = 0
        bargeMinDB = 0; bargeMaxDB = -120
    }

    private func resetCapture() {
        resetBarge()
        preRoll.removeAll(keepingCapacity:true)
        utterance.removeAll(keepingCapacity:true)
        voicedSeconds = 0
        listenHarmonic = 0
        silentSeconds = 0
        speechSeconds = 0
        heardVoice = false
        ready = nil
    }
    func listen() {
        responding = false
        interrupted = false
        resetCapture()
        capturing = true
        signal?("listening",0)
    }
    func beginResponse() {
        resetCapture()
        capturing = true
        responding = true
        playbackFloor = noiseFloor
        interrupted = false
        signal?("thinking",0)
    }
    func finishResponse() {
        if !interrupted { listen() }
    }
    func takeUtterance() -> Data? {
        let value = ready
        ready = nil
        return value
    }

    private func ingest(_ packet:Data,frames:Int,db:Double,crossingRate:Double,bandRatio:Double,pitch:Double) {
        guard capturing,rate > 0 else { return }
        let dt = Double(frames)/rate
        if !responding { signal?("listening",max(0,min(1,(db+55)/55))) }
        // More conservative while the speaker is active; device AEC handles
        // echo first, this threshold handles residual noise. Tune on-device.
        let threshold = responding ? max(-30,min(-17,max(noiseFloor,playbackFloor)+18)) : max(-45,min(-25,noiseFloor+12))
        let speechBandOK = bandRatio >= 0.16 && crossingRate >= 80 && crossingRate <= 8000
        let voiced = db > threshold && speechBandOK
        let pitched = voiced && pitch >= 0.52
        if !heardVoice {
            preRoll.append(packet)
            let limit = Int(rate*(responding ? 0.90 : 0.40))*2
            if preRoll.count > limit { preRoll.removeFirst(preRoll.count-limit) }
            if responding {
                // Energy alone is not speech. Reject brief transients and
                // stationary noise; allow short gaps between syllables.
                let plausible = voiced
                if bargeWindow == 0 && !plausible {
                    playbackFloor = max(-75,min(-35,playbackFloor*0.96+db*0.04))
                    return
                }
                bargeWindow += dt
                if plausible {
                    bargeVoiced += dt
                    if pitched { bargeHarmonic += dt }
                    bargeGap = 0
                    bargeMinDB = min(bargeMinDB,db)
                    bargeMaxDB = max(bargeMaxDB,db)
                } else {
                    bargeGap += dt
                }
                if bargeGap > 0.14 {
                    resetBarge()
                    return
                }
                let minimum = playing ? 0.55 : 0.40
                let enough = bargeWindow >= minimum && bargeVoiced >= minimum*0.78
                    && bargeHarmonic >= 0.12 && bargeMaxDB-bargeMinDB >= 3.0 && plausible
                if !enough {
                    if bargeWindow >= 0.90 {
                        // Persistent, unmodulated noise: learn its floor
                        // gradually rather than cutting the response.
                        playbackFloor = max(-75,min(-35,playbackFloor*0.8+db*0.2))
                        resetBarge()
                    }
                    return
                }
            } else {
                if voiced {
                    voicedSeconds += dt
                    if pitched { listenHarmonic += dt }
                    if voicedSeconds > 0.70 && listenHarmonic < 0.06 {
                        voicedSeconds = 0;listenHarmonic = 0
                        noiseFloor = max(-75,min(-35,noiseFloor*0.9+db*0.1))
                    }
                } else {
                    voicedSeconds = 0;listenHarmonic = 0
                    noiseFloor = max(-75,min(-35,noiseFloor*0.98+db*0.02))
                }
                guard voicedSeconds >= 0.18 && listenHarmonic >= 0.06 else { return }
            }
            heardVoice = true
            utterance = preRoll
            preRoll.removeAll(keepingCapacity:true)
            speechSeconds = Double(utterance.count/2)/rate
            silentSeconds = 0
            if responding {
                responding = false
                interrupted = true
                stopPlayback()
                signal?("interrupted",0)
                onBargeIn?()
            }
            return
        }
        utterance.append(packet)
        speechSeconds += dt
        silentSeconds = voiced ? 0 : silentSeconds+dt
        // Bound upload to the existing 2 MiB STT limit, even at 96 kHz.
        if silentSeconds >= 0.72 || speechSeconds >= 15 || utterance.count >= 1_800_000 {
            capturing = false
            ready = Self.wav(utterance,rate:Int(rate.rounded()))
            utterance.removeAll(keepingCapacity:true)
            signal?("processing",0)
        }
    }

    private static func wav(_ pcm:Data,rate:Int) -> Data {
        var data = Data()
        func u16(_ x:UInt16) { var v=x.littleEndian;withUnsafeBytes(of:&v){data.append(contentsOf:$0)} }
        func u32(_ x:UInt32) { var v=x.littleEndian;withUnsafeBytes(of:&v){data.append(contentsOf:$0)} }
        data.append(contentsOf:"RIFF".utf8);u32(UInt32(36+pcm.count))
        data.append(contentsOf:"WAVEfmt ".utf8);u32(16);u16(1);u16(1)
        u32(UInt32(rate));u32(UInt32(rate*2));u16(2);u16(16)
        data.append(contentsOf:"data".utf8);u32(UInt32(pcm.count));data.append(pcm)
        return data
    }

    func play(_ data:Data) throws {
        guard let player,engine?.isRunning == true,!interrupted else { throw MobileError("Motor de voz no disponible.") }
        if playing { stopPlayback() }
        playbackGeneration += 1
        // The existing Fish endpoint returns validated mono 44.1 kHz PCM WAV.
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString+".wav")
        defer { try? FileManager.default.removeItem(at:url) }
        try data.write(to:url,options:.atomic)
        let file = try AVAudioFile(forReading:url)
        let format = file.processingFormat
        guard format.sampleRate == outputRate,format.channelCount == 1,
              format.commonFormat == .pcmFormatFloat32,!format.isInterleaved,
              file.length > 0,file.length <= 2_100_000,
              let buffer = AVAudioPCMBuffer(pcmFormat:format,frameCapacity:AVAudioFrameCount(file.length)) else {
            throw MobileError("Formato Fish no compatible con modo Live. Usa modo clásico.")
        }
        try file.read(into:buffer)
        guard buffer.frameLength > 0 else { throw MobileError("Audio vacío.") }
        // Boost the actual PCM before the player node so its voice-processing
        // echo reference includes the amplified signal. +3 dB, with a smooth
        // soft knee and a ceiling below full scale to avoid hard clipping.
        if let samples = buffer.floatChannelData?[0] {
            let gain: Float = 1.4125375
            let knee: Float = 0.75
            let ceiling: Float = 0.98
            let headroom = ceiling - knee
            for i in 0..<Int(buffer.frameLength) {
                let original = samples[i]
                guard original.isFinite else { samples[i] = 0; continue }
                let boosted = original * gain
                let magnitude = abs(boosted)
                let limited = magnitude <= knee
                    ? magnitude
                    : knee + headroom * tanh((magnitude - knee) / headroom)
                samples[i] = boosted < 0 ? -limited : limited
            }
        }
        let epoch = playbackGeneration
        playing = true
        signal?("speaking",0)
        player.scheduleBuffer(buffer,completionCallbackType:.dataPlayedBack) { @Sendable [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self,self.playbackGeneration == epoch else { return }
                self.playing = false
                if self.responding { self.signal?("thinking",0) }
            }
        }
        if !player.isPlaying { player.play() }
    }
    private func stopPlayback() {
        playbackGeneration += 1
        playing = false
        player?.stop()
    }
    func stop() {
        generation += 1
        if let configurationObserver { NotificationCenter.default.removeObserver(configurationObserver) }
        configurationObserver = nil
        stopPlayback()
        if let engine {
            engine.stop()
            if inputTap { engine.inputNode.removeTap(onBus:0) }
            if outputTap { player?.removeTap(onBus:0) }
            if let player { engine.detach(player) }
        }
        inputTap = false
        inputFormat = nil
        outputTap = false
        engine = nil
        player = nil
        capturing = false
        responding = false
        interrupted = false
        resetCapture()
        noiseFloor = -55
        if ownsSession {
            try? AVAudioSession.sharedInstance().setActive(false,options:.notifyOthersOnDeactivation)
            ownsSession = false
        }
        signal?("idle",0)
    }
}
