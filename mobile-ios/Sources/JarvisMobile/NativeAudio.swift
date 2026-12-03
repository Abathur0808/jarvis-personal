import Foundation
@preconcurrency import AVFoundation
@preconcurrency import Speech

@MainActor
final class NativeAudio {
    private var recorder: AVAudioRecorder?
    private var player: AVAudioPlayer?
    private var recording: URL?
    private var meter: Task<Void,Never>?
    private var recognition: SFSpeechRecognitionTask?
    private var recognitionWaiter: CheckedContinuation<String,Error>?
    private var recognitionTimeout: Task<Void,Never>?
    var signal: ((String,Double) -> Void)?
    var isRecording: Bool { recorder != nil }
    var hasCapture: Bool { recorder == nil && recording != nil && FileManager.default.fileExists(atPath: recording!.path) }
    private(set) var hadSpeech = false
    var isPlaying: Bool { player != nil }

    // Local, conservative energy-based endpointing. No audio is sent while armed.
    func start(automatic: Bool = false) async throws {
        guard recorder == nil else { throw MobileError("Ya estás grabando.") }
        let allowed = await AVAudioApplication.requestRecordPermission()
        guard allowed, !Task.isCancelled else { throw MobileError("Permiso de micrófono no concedido.") }
        reset()
        hadSpeech = false
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode:.default, options:[.defaultToSpeaker,.allowBluetooth])
        try session.setActive(true)
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString+".m4a")
        recording = url
        do {
            let r = try AVAudioRecorder(url:url,settings:[
                AVFormatIDKey:kAudioFormatMPEG4AAC, AVSampleRateKey:16000,
                AVNumberOfChannelsKey:1, AVEncoderBitRateKey:48000
            ])
            r.isMeteringEnabled = true
            guard r.record(forDuration:15) else { throw MobileError("No se pudo iniciar la grabación.") }
            recorder = r
            signal?("listening",0)
            meter = Task { [weak self] in
                var voiced = 0
                var quiet = 0
                var ticks = 0
                var floor: Float = -60
                while !Task.isCancelled, let self, let r = self.recorder {
                    r.updateMeters()
                    let db = r.averagePower(forChannel:0)
                    self.signal?("listening",r.isRecording ? Self.level(db) : 0)
                    ticks += 1
                    if automatic && r.isRecording {
                        let threshold = max(-45, min(-25, floor + 12))
                        if db > threshold {
                            voiced += 1
                            quiet = 0
                            if voiced >= 3 { self.hadSpeech = true }
                        } else {
                            voiced = 0
                            quiet += 1
                            if !self.hadSpeech { floor = min(-35, floor * 0.96 + db * 0.04) }
                        }
                    }
                    if !r.isRecording || (automatic && ((self.hadSpeech && quiet >= 11) || (!self.hadSpeech && ticks >= 150))) {
                        do { _ = try self.finish(); self.signal?("recorded",0) }
                        catch { self.reset(); self.signal?("error",0) }
                        break
                    }
                    try? await Task.sleep(for:.milliseconds(80))
                }
            }
        } catch { reset(); throw error }
    }
    func finish() throws -> Data {
        guard let r = recorder, let url = recording else { throw MobileError("No hay grabación.") }
        r.stop()
        recorder = nil
        meter?.cancel(); meter = nil
        try? AVAudioSession.sharedInstance().setActive(false, options:.notifyOthersOnDeactivation)
        let data = try Data(contentsOf:url)
        guard !data.isEmpty, data.count <= 2*1024*1024 else { reset(); throw MobileError("Grabación inválida.") }
        signal?("processing",0)
        return data
    }
    func captureData() throws -> Data {
        guard hasCapture, let recording else { throw MobileError("No hay captura terminada.") }
        return try Data(contentsOf:recording)
    }
    func prepareLocalSpeech() async throws -> SFSpeechRecognizer {
        let authorization = await withCheckedContinuation { (c: CheckedContinuation<SFSpeechRecognizerAuthorizationStatus,Never>) in
            SFSpeechRecognizer.requestAuthorization { c.resume(returning:$0) }
        }
        guard authorization == .authorized, !Task.isCancelled else { throw MobileError("Permiso de reconocimiento no concedido.") }
        guard let engine = [Locale(identifier:"es-CL"),Locale(identifier:"es-ES"),Locale(identifier:"es-MX")].compactMap({SFSpeechRecognizer(locale:$0)}).first(where:{$0.isAvailable && $0.supportsOnDeviceRecognition}) else {
            throw MobileError("Reconocimiento local en español no disponible en este iPhone. Puedes reproducir la captura o usar texto.")
        }
        return engine
    }
    func localTranscript() async throws -> String {
        guard hasCapture, let url = recording else { throw MobileError("No hay grabación terminada.") }
        let engine = try await prepareLocalSpeech()
        try Task.checkCancellation()
        let request = SFSpeechURLRecognitionRequest(url:url)
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = false
        return try await withCheckedThrowingContinuation { continuation in
            recognitionWaiter = continuation
            recognition = engine.recognitionTask(with:request) { [weak self] result,error in
                let final = result?.isFinal == true ? result?.bestTranscription.formattedString : nil
                let failed = error != nil
                Task { @MainActor [weak self] in
                    if let final { self?.completeRecognition(.success(final)) }
                    else if failed { self?.completeRecognition(.failure(MobileError("No se pudo transcribir localmente."))) }
                }
            }
            recognitionTimeout = Task { [weak self] in
                try? await Task.sleep(for:.seconds(20))
                if !Task.isCancelled { self?.completeRecognition(.failure(MobileError("Tiempo de transcripción agotado."))) }
            }
        }
    }
    private func completeRecognition(_ result: Result<String,Error>) {
        guard let c = recognitionWaiter else { return }
        recognitionWaiter = nil
        recognitionTimeout?.cancel(); recognitionTimeout = nil
        recognition?.cancel(); recognition = nil
        c.resume(with:result)
    }
    func replay() throws {
        guard let url = recording, recorder == nil else { throw MobileError("No hay captura terminada.") }
        try play(Data(contentsOf:url),boostVoice:false)
    }
    func play(_ data: Data,boostVoice:Bool = true) throws {
        stopPlayback()
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playback,mode:.default)
        try session.setActive(true)
        do {
            let p = try AVAudioPlayer(data:boostVoice ? VoiceBoost.wav(data) : data)
            p.volume = 1
            p.isMeteringEnabled = true
            guard p.prepareToPlay(),p.play() else { throw MobileError("iOS no pudo reproducir el audio.") }
            player = p
            signal?("speaking",0)
            meter = Task { [weak self] in
                while !Task.isCancelled, let self, let p = self.player, p.isPlaying {
                    p.updateMeters()
                    self.signal?("speaking",Self.level(p.averagePower(forChannel:0)))
                    try? await Task.sleep(for:.milliseconds(80))
                }
                if !Task.isCancelled { self?.stopPlayback() }
            }
        } catch { stopPlayback(); throw error }
    }
    func stopPlayback() {
        player?.stop(); player = nil
        meter?.cancel(); meter = nil
        try? AVAudioSession.sharedInstance().setActive(false,options:.notifyOthersOnDeactivation)
        signal?("idle",0)
    }
    func reset() {
        recorder?.stop(); recorder = nil
        completeRecognition(.failure(MobileError("Captura cancelada.")))
        stopPlayback()
        if let recording { try? FileManager.default.removeItem(at:recording) }
        recording = nil
    }
    static func level(_ db: Float) -> Double { max(0,min(1,(Double(db)+55)/55)) }
}
