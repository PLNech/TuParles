// Run with: swift scripts/bench_mac_paste.swift
// Focus the editor and dictate into it. Only matched timing measurements go to stdout.
import AppKit
import Darwin

private let secondsPerTick: Double = {
    var timebase = mach_timebase_info_data_t()
    mach_timebase_info(&timebase)
    return Double(timebase.numer) / Double(timebase.denom) / 1_000_000_000
}()

private func now() -> Double {
    Double(mach_absolute_time()) * secondsPerTick
}

private struct Delivery: Hashable {
    let stop: Double
    let returned: Double
    let characters: Int

    private static let pattern = try! NSRegularExpression(
        pattern: #"^take #[0-9]+ delivered: [^,]*, ([0-9]+) chars, .*stop_mono_s=([0-9]+\.[0-9]+), delivery_mono_s=([0-9]+\.[0-9]+)$"#
    )

    init?(_ line: String) {
        guard let match = Self.pattern.firstMatch(in: line, range: NSRange(line.startIndex..., in: line)),
              let countRange = Range(match.range(at: 1), in: line),
              let stopRange = Range(match.range(at: 2), in: line),
              let returnedRange = Range(match.range(at: 3), in: line),
              let characters = Int(line[countRange]), characters > 0,
              let stop = Double(line[stopRange]),
              let returned = Double(line[returnedRange]), returned >= stop
        else { return nil }
        self.stop = stop
        self.returned = returned
        self.characters = characters
    }
}

private final class LogTail {
    private let url = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Logs/TuParles/daemon.log")
    private var file: FileHandle?
    private var fileNumber: NSNumber?
    private var offset: UInt64 = 0
    private var partial = Data()

    func readNewDeliveries() -> [Delivery] {
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
              let number = attrs[.systemFileNumber] as? NSNumber,
              let size = (attrs[.size] as? NSNumber)?.uint64Value
        else {
            close()
            return []
        }
        // A newly opened or truncated file starts at EOF, never at old records.
        if file == nil || fileNumber != number || size < offset {
            close()
            if let handle = try? FileHandle(forReadingFrom: url),
               let end = try? handle.seekToEnd() {
                file = handle
                offset = end
                fileNumber = number
            }
            return []
        }
        guard size > offset, let file else { return [] }
        do {
            guard let data = try file.read(upToCount: 65_536) else { return [] }
            offset += UInt64(data.count)
            partial.append(data)
        } catch {
            close()
            return []
        }
        guard let newline = partial.lastIndex(of: 0x0A) else {
            if partial.count > 65_536 { partial.removeAll() }
            return []
        }
        let lines = String(decoding: partial.prefix(upTo: newline), as: UTF8.self)
        partial = Data(partial.suffix(from: partial.index(after: newline)))
        return lines.split(separator: "\n").compactMap { Delivery(String($0)) }
    }

    var isOpen: Bool { file != nil }

    func close() {
        try? file?.close()
        file = nil
        fileNumber = nil
        partial.removeAll()
    }
}

private struct Paste {
    let inserted: Double
    let characters: Int
    var drawn: Double?
    var reported = false
}

private final class PasteView: NSTextView {
    var onInsert: ((Double, Int) -> Void)?
    var onDraw: ((Double) -> Void)?
    private var baseline: Int?
    private var waitingForDraw = false

    override func paste(_ sender: Any?) {
        let selection = selectedRange()
        let existing = string as NSString
        guard selection.location <= existing.length,
              selection.length <= existing.length - selection.location
        else { return }
        baseline = string.unicodeScalars.count
            - existing.substring(with: selection).unicodeScalars.count
        defer { baseline = nil }
        super.paste(sender)
    }

    override func didChangeText() {
        let insertion = now()
        super.didChangeText()
        guard let baseline else { return }
        self.baseline = nil
        let characters = string.unicodeScalars.count - baseline
        guard characters > 0 else { return }
        waitingForDraw = true
        onInsert?(insertion, characters)
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        if waitingForDraw {
            waitingForDraw = false
            onDraw?(now())
        }
    }
}

private final class Receiver: NSObject, NSApplicationDelegate {
    private let tail = LogTail()
    private let started = now()
    private let tolerance = 0.35
    private let retention = 4.0
    private var window: NSWindow?
    private var timer: Timer?
    private var status: NSTextField?
    private var pastes: [Paste] = []
    private var deliveries: Set<Delivery> = []
    private var matched: Set<Delivery> = []
    private var watching = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        let app = NSApplication.shared
        installMenu(app)
        _ = tail.readNewDeliveries()
        watching = tail.isOpen

        let contentRect = NSRect(x: 0, y: 0, width: 660, height: 300)
        let window = NSWindow(
            contentRect: contentRect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        self.window = window
        window.title = "TuParles Paste Benchmark"
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 440, height: 210)

        let scroll = NSScrollView(frame: contentRect)
        scroll.hasVerticalScroller = true
        let editor = PasteView(frame: scroll.contentView.bounds)
        editor.autoresizingMask = [.width]
        editor.isVerticallyResizable = true
        editor.textContainer?.widthTracksTextView = true
        editor.isRichText = false
        editor.isAutomaticQuoteSubstitutionEnabled = false
        editor.isAutomaticDashSubstitutionEnabled = false
        editor.isAutomaticTextReplacementEnabled = false
        editor.allowsUndo = false
        editor.font = .systemFont(ofSize: 15)
        editor.textContainerInset = NSSize(width: 12, height: 10)
        editor.onInsert = { [weak self] time, characters in
            self?.pastes.append(Paste(inserted: time, characters: characters))
            self?.status?.stringValue = "Paste inserted. Checking the daemon timing log…"
        }
        editor.onDraw = { [weak self] time in
            guard let self else { return }
            for index in self.pastes.indices where self.pastes[index].drawn == nil {
                self.pastes[index].drawn = time
            }
        }
        scroll.documentView = editor

        let status = NSTextField(wrappingLabelWithString: "")
        status.font = .monospacedDigitSystemFont(ofSize: 13, weight: .regular)
        self.status = status
        showWaitingStatus()
        let content = NSView(frame: contentRect)
        scroll.translatesAutoresizingMaskIntoConstraints = false
        status.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(scroll)
        content.addSubview(status)
        NSLayoutConstraint.activate([
            scroll.topAnchor.constraint(equalTo: content.topAnchor),
            scroll.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            status.topAnchor.constraint(equalTo: scroll.bottomAnchor, constant: 10),
            status.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 12),
            status.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -12),
            status.bottomAnchor.constraint(equalTo: content.bottomAnchor, constant: -10),
        ])
        window.contentView = content
        window.center()
        window.makeFirstResponder(editor)
        window.makeKeyAndOrderFront(nil)
        if #available(macOS 14.0, *) {
            app.activate()
        } else {
            app.activate(ignoringOtherApps: true)
        }

        let timer = Timer(timeInterval: 0.10, target: self, selector: #selector(poll), userInfo: nil, repeats: true)
        self.timer = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    private func showWaitingStatus() {
        status?.stringValue = watching
            ? "Target ready. Dictate into this editor with the TuParles chord."
            : "Waiting for ~/Library/Logs/TuParles/daemon.log."
    }

    private func agrees(_ paste: Paste, _ delivery: Delivery) -> Bool {
        paste.characters == delivery.characters && paste.inserted >= delivery.stop
            && abs(paste.inserted - delivery.returned) <= tolerance
    }

    @objc private func poll() {
        let time = now()
        deliveries.formUnion(tail.readNewDeliveries().filter {
            $0.stop >= started && abs($0.returned - time) <= retention
        })
        if watching != tail.isOpen {
            watching = tail.isOpen
            showWaitingStatus()
        }

        // Wait until the correlation window closes. Ambiguous matches are left
        // unanswered, including repeated pastes with the same character count.
        for delivery in deliveries.subtracting(matched) where time >= delivery.returned + 2 * tolerance {
            let candidates = pastes.indices.filter { agrees(pastes[$0], delivery) }
            guard candidates.count == 1, let index = candidates.first else { continue }
            let paste = pastes[index]
            guard !paste.reported, let draw = paste.drawn,
                  deliveries.filter({ agrees(paste, $0) }).count == 1 else { continue }
            pastes[index].reported = true
            matched.insert(delivery)
            let insertionMS = 1_000 * (paste.inserted - delivery.stop)
            let drawMS = 1_000 * (draw - delivery.stop)
            let verdict = drawMS <= 500 ? "Within 500 ms" : "Over 500 ms"
            status?.stringValue = String(
                format: "%@ · stop → insert %.1f ms · stop → draw %.1f ms",
                verdict, insertionMS, drawMS
            )
            let result = String(format: "{\"stop_to_insert_ms\":%.1f,\"stop_to_draw_ms\":%.1f}\n", locale: Locale(identifier: "en_US_POSIX"), insertionMS, drawMS)
            FileHandle.standardOutput.write(Data(result.utf8))
        }

        let cutoff = time - retention
        if let latest = pastes.last, latest.inserted < cutoff, !latest.reported {
            status?.stringValue = "Paste observed here. No unique daemon timing match."
        } else if let latest = deliveries.max(by: { $0.returned < $1.returned }),
                  latest.returned < cutoff, !matched.contains(latest), pastes.isEmpty {
            status?.stringValue = "Daemon delivery logged. No matching paste observed in this editor."
        }
        pastes.removeAll { $0.inserted < cutoff }
        deliveries = deliveries.filter { $0.returned >= cutoff }
        matched.formIntersection(deliveries)
    }

    private func installMenu(_ app: NSApplication) {
        let menu = NSMenu()
        let applicationItem = NSMenuItem()
        menu.addItem(applicationItem)
        let applicationMenu = NSMenu()
        applicationMenu.addItem(withTitle: "Quit Benchmark", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        applicationItem.submenu = applicationMenu

        let editItem = NSMenuItem()
        menu.addItem(editItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSTextView.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSTextView.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        app.mainMenu = menu
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    func applicationWillTerminate(_ notification: Notification) {
        timer?.invalidate()
        tail.close()
    }
}

private let app = NSApplication.shared
private let receiver = Receiver()
app.setActivationPolicy(.regular)
app.delegate = receiver
app.run()
