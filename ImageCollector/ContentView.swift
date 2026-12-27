import SwiftUI

/// The brand accent from the asset catalog, kept even when the system accent is set.
private let accent = Color("AccentColor")

/// What the review canvas shows: the candidate, the comparison sheet, or one compared file at full size.
private enum ReviewDisplay: Hashable {
    case original, comparison, match(Int)
}

struct ContentView: View {
    @ObservedObject var model: SearchModel
    @State private var reviewDisplay = ReviewDisplay.original
    @State private var imageScale: CGFloat = 1
    @State private var imageCenterRequest = 0
    @AppStorage("review.detailsVisible") private var showReviewDetails = false
    @AppStorage("review.detailsHeight") private var reviewDetailsHeight = 105.0
    @State private var detailsDragStartHeight: CGFloat?
    @AppStorage("review.sidebarVisible") private var showSidebar = true

    var body: some View {
        HStack(spacing: 0) {
            if showSidebar {
                sidebar.frame(width: 260).ignoresSafeArea(.container, edges: .top)
                Divider()
            }
            VStack(spacing: 0) {
                topbar
                Divider()
                if model.review?.authentication == true { authentication }
                else if let image = model.image { reviewCanvas(image) }
                else { emptyCanvas }
                Divider()
                bottomBar
                if model.showLogs { logPanel }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Color(nsColor: .windowBackgroundColor))
        }
        .overlay(alignment: .topLeading) { titleHeader }
        .tint(accent)
        .sheet(isPresented: $model.showSettings) { SettingsView(model: model) }
        .sheet(item: $model.pendingSearch) { request in
            SearchDestinationView(model: model, request: request)
        }
        .alert(L10n.string("error.alert_title"), isPresented: Binding(get: { model.errorMessage != nil }, set: { if !$0 { model.errorMessage = nil } })) {
            Button(L10n.string("action.close"), role: .cancel) { model.errorMessage = nil }
            Button(L10n.string("action.show_logs")) { model.showLogs = true; model.errorMessage = nil }
        } message: { Text(model.errorMessage ?? "") }
        .onChange(of: model.review?.id) { _, _ in reviewDisplay = model.comparison != nil ? .comparison : .original; imageScale = 1 }
        .onChange(of: reviewDisplay) { _, display in
            if display == .comparison {
                imageScale = 1
                imageCenterRequest += 1
            }
        }
    }

    /// Stays beside the window controls whether or not the sidebar is shown.
    private var titleHeader: some View {
        HStack(spacing: 6) {
            Image(nsImage: NSApp.applicationIconImage)
                .resizable().interpolation(.high).frame(width: 20, height: 20)
                .accessibilityHidden(true)
            Text(AppIdentity.displayName).font(.system(size: 13, weight: .semibold))
        }
        .frame(height: MainWindowLayout.titleBarHeight)
        .padding(.leading, 86)
        .accessibilityElement(children: .combine)
        .allowsHitTesting(false)
        .ignoresSafeArea(.container, edges: .top)
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            Color.clear.frame(height: MainWindowLayout.titleBarHeight).padding(.bottom, 14)

            Text(L10n.string("search.new")).font(.system(size: 11, weight: .semibold)).foregroundStyle(.secondary).padding(.bottom, 12)
            Picker(L10n.string("search.mode"), selection: $model.configuration.mode) {
                ForEach(SearchMode.allCases) { mode in Text(mode.title).tag(mode) }
            }.pickerStyle(.segmented).labelsHidden().disabled(model.running)

            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField(model.configuration.mode == .person ? L10n.string("search.person_placeholder") : L10n.string("search.general_placeholder"), text: $model.configuration.query)
                    .textFieldStyle(.plain).onSubmit { if model.canStart { model.start() } }
                    .accessibilityIdentifier("queryField")
                if !model.recentSearches.isEmpty { recentSearchesMenu }
            }
            .padding(11).background(.background, in: RoundedRectangle(cornerRadius: 9))
            .overlay(RoundedRectangle(cornerRadius: 9).strokeBorder(.quaternary))
            .padding(.top, 14).disabled(model.running)

            Text(model.configuration.mode.detail).font(.system(size: 11)).foregroundStyle(.secondary)
                .lineSpacing(4).fixedSize(horizontal: false, vertical: true).padding(.top, 9)

            Button(action: model.start) {
                HStack {
                    Image(systemName: "magnifyingglass")
                    Text(L10n.string("action.find_images")).fontWeight(.semibold)
                    Spacer()
                    Text(L10n.string("shortcut.search")).font(.system(size: 11)).opacity(0.65)
                }.padding(.vertical, 5).frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent).controlSize(.large)
            .disabled(!model.canStart).padding(.top, 18).accessibilityIdentifier("startSearch")

            VStack(spacing: 12) {
                detailRow(L10n.string("search.engine"), value: L10n.string("engine.duckduckgo"))
                detailRow(L10n.string("summary.minimum_size"), value: L10n.format("summary.minimum_value", model.configuration.minimumSize))
                detailRow(L10n.string("summary.count"), value: model.configuration.count == -1 ? L10n.string("summary.unlimited") : L10n.format("summary.count_value", model.configuration.count))
                detailRow(L10n.string("summary.safesearch"), value: model.configuration.safeSearch == "off" ? L10n.string("safesearch.off") : model.configuration.safeSearch == "moderate" ? L10n.string("summary.ddg_moderate") : L10n.string("summary.ddg_strict"))
            }.padding(.top, 24)
            Button { model.showSettings = true } label: {
                Label(L10n.string("settings.title"), systemImage: "slider.horizontal.3").font(.system(size: 12))
            }.buttonStyle(.plain).foregroundStyle(accent).padding(.top, 16)

            Divider().padding(.vertical, 24)
            HStack {
                Text(L10n.string("collection.title")).font(.system(size: 11, weight: .semibold)).foregroundStyle(.secondary)
                Spacer()
                Text("\(model.savedCount)").font(.system(size: 11, weight: .medium, design: .monospaced)).foregroundStyle(.secondary)
            }
            if model.savedResults.isEmpty {
                VStack(alignment: .leading, spacing: 7) {
                    Text(L10n.string("collection.empty")).font(.system(size: 12))
                    Text(L10n.string("collection.quality")).font(.system(size: 10)).foregroundStyle(.secondary)
                }.foregroundStyle(.secondary).padding(.vertical, 20)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        ForEach(model.savedResults) { item in
                            HStack(spacing: 9) {
                                ZStack {
                                    RoundedRectangle(cornerRadius: 5).fill(.quaternary.opacity(0.5))
                                    if let image = model.thumbnails[item.id] {
                                        // Whole image, original aspect ratio, inside the square cell.
                                        Image(nsImage: image).resizable().scaledToFit().clipShape(RoundedRectangle(cornerRadius: 3))
                                    } else { Image(systemName: "photo").foregroundStyle(.secondary) }
                                }.frame(width: 42, height: 42).accessibilityIdentifier("savedThumbnail")
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(item.title).font(.system(size: 11, weight: .medium)).lineLimit(1)
                                    Text(item.dimensions).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
                                }
                                Spacer(minLength: 0)
                            }
                            .contentShape(Rectangle()).onTapGesture {
                                if let path = item.path { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) }
                            }
                        }
                    }.padding(.top, 14)
                }
            }
            Spacer(minLength: 8)
            Button(action: model.openOutput) {
                HStack {
                    Image(systemName: "folder")
                    Text(L10n.string("action.open_destination"))
                    Spacer()
                    Image(systemName: "arrow.up.right").font(.system(size: 10))
                }.font(.system(size: 12)).padding(.vertical, 10)
            }.buttonStyle(.plain)
            Text(model.destinationDisplayPath)
                .font(.system(size: 10)).foregroundStyle(.tertiary).lineLimit(1).truncationMode(.middle)
                .padding(.bottom, 20)
        }
        .padding(.horizontal, 23)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.6))
    }

    private var recentSearchesMenu: some View {
        Menu {
            Section(L10n.string("history.title")) {
                ForEach(model.recentSearches, id: \.self) { entry in
                    Button(L10n.format("history.entry", entry.query, entry.mode.title)) { model.useRecentSearch(entry) }
                }
            }
            Divider()
            Button(L10n.string("history.clear"), role: .destructive) { model.clearSearchHistory() }
        } label: {
            Image(systemName: "clock.arrow.circlepath").foregroundStyle(.secondary)
        }
        .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
        .help(L10n.string("history.title"))
        .accessibilityLabel(L10n.string("history.title")).accessibilityIdentifier("recentSearches")
    }

    private func detailRow(_ title: String, value: String) -> some View {
        HStack {
            Text(title).foregroundStyle(.secondary)
            Spacer()
            Text(value).fontWeight(.medium)
        }.font(.system(size: 11))
    }

    private var topbar: some View {
        HStack(spacing: 12) {
            Button {
                withAnimation(.easeInOut(duration: 0.15)) { showSidebar.toggle() }
            } label: { Image(systemName: "sidebar.left").frame(width: 22, height: 22) }
                .buttonStyle(.borderless)
                .help(L10n.string(showSidebar ? "review.hide_sidebar" : "review.show_sidebar"))
                .accessibilityLabel(L10n.string(showSidebar ? "review.hide_sidebar" : "review.show_sidebar"))
                .accessibilityIdentifier("toggleSidebar")
                .keyboardShortcut("s", modifiers: [.command, .option])
            VStack(alignment: .leading, spacing: 4) {
                Text(model.running ? model.configuration.query.isEmpty ? L10n.string("search.preparation") : model.configuration.query : L10n.string("search.title"))
                    .font(.system(size: 18, weight: .semibold)).lineLimit(1)
                Text(model.running ? L10n.format("search.mode_title", model.configuration.mode.title) : L10n.string("search.subtitle"))
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            }
            Spacer()
            // The empty canvas shows the detailed progress; while reviewing, keep a compact line here.
            if model.running && model.review != nil && !model.progress.isEmpty {
                Text(model.progress.map(\.summary).joined(separator: "   "))
                    .font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary).lineLimit(1)
                    .help(L10n.string("progress.title")).accessibilityIdentifier("searchProgress")
            }
            if model.running {
                HStack(spacing: 6) {
                    Circle().fill(model.stopping ? Color(nsColor: .secondaryLabelColor) : accent).frame(width: 6, height: 6)
                    Text(model.stopping ? L10n.string("status.stopping_badge") : model.review == nil ? L10n.string("status.searching_badge") : L10n.string("status.review_badge")).font(.system(size: 11))
                }.padding(.horizontal, 11).padding(.vertical, 7).background(accent.opacity(0.07), in: Capsule())
                Button(L10n.string("action.stop"), action: model.stop).disabled(model.stopping)
            }
            Button { model.showLogs.toggle() } label: { Image(systemName: "text.alignleft").frame(width: 22, height: 22) }
                .buttonStyle(.borderless).help(L10n.string("action.show_logs"))
                .accessibilityLabel(L10n.string("action.show_logs")).accessibilityIdentifier("toggleLogs")
        }.padding(.horizontal, 20).padding(.top, model.review == nil ? 28 : 12).padding(.bottom, model.review == nil ? 20 : 10)
    }

    private var emptyCanvas: some View {
        VStack(spacing: 0) {
            Spacer(minLength: 24)
            ZStack {
                RoundedRectangle(cornerRadius: 18).fill(accent.opacity(0.05)).frame(width: 134, height: 150).rotationEffect(.degrees(-15)).offset(x: -50, y: 5)
                RoundedRectangle(cornerRadius: 18).fill(accent.opacity(0.07)).frame(width: 134, height: 150).rotationEffect(.degrees(14)).offset(x: 50, y: 5)
                RoundedRectangle(cornerRadius: 18).fill(Color(nsColor: .controlBackgroundColor))
                    .shadow(color: .black.opacity(0.06), radius: 22, y: 8).frame(width: 146, height: 162)
                Image(systemName: model.running ? "sparkle.magnifyingglass" : "photo.badge.magnifyingglass")
                    .font(.system(size: 56, weight: .ultraLight)).foregroundStyle(accent)
            }.frame(height: model.running ? 140 : 200)
            Text(model.running ? model.activity?.message ?? L10n.string("empty.searching") : L10n.string("empty.title"))
                .font(.system(size: 24, weight: .semibold)).padding(.top, 20)
            Text(model.running ? model.activity?.detail ?? L10n.string("empty.searching_help") : L10n.string("empty.subtitle"))
                .font(.system(size: 13)).foregroundStyle(.secondary).lineSpacing(6).multilineTextAlignment(.center).padding(.top, 13)
            if model.running, let activity = model.activity {
                TimelineView(.periodic(from: activity.startedAt, by: 1)) { context in
                    Text(L10n.format("activity.elapsed", max(0, Int(context.date.timeIntervalSince(activity.startedAt)))))
                        .font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary)
                }.padding(.top, 10).accessibilityIdentifier("activityElapsed")
            }
            if model.running, let notice = model.skippedHostNotice {
                Label(notice, systemImage: "clock.badge.exclamationmark")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(12).frame(maxWidth: 460, alignment: .leading)
                    .background(accent.opacity(0.06), in: RoundedRectangle(cornerRadius: 8))
                    .padding(.top, 18).accessibilityIdentifier("skippedHostNotice")
            }
            if model.running && !model.progress.isEmpty {
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(model.progress) { item in
                        VStack(alignment: .leading, spacing: 5) {
                            Text(item.summary).font(.system(size: 12, weight: .medium).monospacedDigit())
                            ProgressView(value: item.fraction).tint(item.state == "failed" ? Color(nsColor: .secondaryLabelColor) : accent)
                            if let detail = item.detail {
                                Text(detail).font(.system(size: 10)).foregroundStyle(.secondary)
                            }
                        }
                    }
                }.frame(width: 300).padding(.top, 26)
                .accessibilityElement(children: .combine).accessibilityLabel(L10n.string("progress.title"))
            } else if model.running {
                ProgressView().controlSize(.small).padding(.top, 26)
            } else {
                HStack(spacing: 28) {
                    feature("rectangle.expand.vertical", L10n.string("feature.original"))
                    feature("square.on.square", L10n.string("feature.duplicates"))
                    feature("hand.tap", L10n.string("feature.selection"))
                }.padding(.top, 38)
            }
            Spacer(minLength: 24)
            if !model.running {
                HStack(spacing: 9) {
                    Image(systemName: "info.circle")
                    Text(L10n.string(model.windowlessBrowserEnabled ? "empty.windowless_browser_help" : "empty.browser_help"))
                }.font(.system(size: 11)).foregroundStyle(.tertiary).padding(.bottom, 28)
            }
        }.frame(maxWidth: .infinity, maxHeight: .infinity).padding(.horizontal, 24)
    }

    private func feature(_ icon: String, _ title: String) -> some View {
        VStack(spacing: 10) {
            Image(systemName: icon).font(.system(size: 18, weight: .light))
            Text(title).font(.system(size: 10))
        }.foregroundStyle(.secondary)
    }

    private func reviewCanvas(_ image: NSImage) -> some View {
        GeometryReader { layout in
            // Keep space for the image and review controls when the window shrinks.
            let maximumDetailsHeight = max(44, layout.size.height - 240)
            VStack(spacing: 0) {
                HStack(spacing: 10) {
                    if model.review?.undo == true {
                        Text(L10n.string("review.undo_badge")).font(.system(size: 10, weight: .semibold)).foregroundStyle(accent)
                            .padding(.horizontal, 7).padding(.vertical, 3).background(accent.opacity(0.12), in: Capsule())
                            .accessibilityIdentifier("undoBadge")
                    }
                    Text(model.review?.title ?? L10n.string("review.title")).font(.system(size: 12, weight: .medium)).lineLimit(1)
                    if let size = displayedDimensions {
                        Text(size).font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer()
                    if model.comparison != nil {
                        Picker(L10n.string("review.display"), selection: $reviewDisplay) {
                            Text(L10n.string("review.original")).tag(ReviewDisplay.original)
                            Text(L10n.string("review.comparison")).tag(ReviewDisplay.comparison)
                            ForEach(Array((model.review?.matches ?? []).enumerated()), id: \.offset) { index, match in
                                Text(match.label).tag(ReviewDisplay.match(index))
                            }
                        }.pickerStyle(.segmented).labelsHidden().fixedSize().accessibilityIdentifier("reviewDisplay")
                    }
                    Button { zoomImage(by: -0.5) } label: { Image(systemName: "minus.magnifyingglass") }
                        .buttonStyle(.borderless).help(L10n.string("review.zoom_out")).accessibilityLabel(L10n.string("review.zoom_out")).accessibilityIdentifier("zoomOut")
                    Button { zoomImage(by: 0.5) } label: { Image(systemName: "plus.magnifyingglass") }
                        .buttonStyle(.borderless).help(L10n.string("review.zoom_in")).accessibilityLabel(L10n.string("review.zoom_in")).accessibilityIdentifier("zoomIn")
                    // The source tab now shows the next candidate's page, so it is not offered for a reopened one.
                    if model.review?.undo != true {
                        Button(action: model.openSource) { Label(L10n.string("review.source"), systemImage: "arrow.up.right.square") }.buttonStyle(.borderless)
                    }
                }.padding(.horizontal, 16).padding(.vertical, 8)
                GeometryReader { geometry in
                    ScrollViewReader { proxy in
                        ScrollView([.horizontal, .vertical]) {
                            Image(nsImage: displayedImage(image))
                                .resizable().scaledToFit()
                                // Edge to edge: the canvas background already marks the image bounds.
                                .frame(width: max(1, geometry.size.width) * imageScale, height: max(1, geometry.size.height) * imageScale)
                                .id("reviewImage")
                                .accessibilityIdentifier("reviewImage")
                        }
                        .background(Color(red: 0.075, green: 0.085, blue: 0.105)).accessibilityIdentifier("reviewCanvas")
                        .onChange(of: imageCenterRequest) { _, _ in
                            proxy.scrollTo("reviewImage", anchor: .center)
                        }
                    }
                }
                if showReviewDetails {
                    reviewDetailsDivider(maximumHeight: maximumDetailsHeight)
                }
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 12) {
                        Button {
                            withAnimation(.easeInOut(duration: 0.15)) { showReviewDetails.toggle() }
                        } label: {
                            Label(L10n.string("review.details"), systemImage: showReviewDetails ? "chevron.down" : "chevron.right")
                        }.buttonStyle(.borderless).accessibilityIdentifier("toggleReviewDetails")
                        if model.comparison != nil {
                            Label(L10n.string("review.similar_notice"), systemImage: "square.on.square")
                                .font(.caption).foregroundStyle(.orange)
                        }
                        if !model.replaceableMatches.isEmpty {
                            Toggle(L10n.format("review.replace_smaller", model.replaceableMatches.count), isOn: $model.replaceSmallerExisting)
                                .toggleStyle(.checkbox).font(.caption)
                                .help(L10n.string("review.replace_help"))
                                .accessibilityIdentifier("replaceSmallerExisting")
                        }
                        Spacer(minLength: 8)
                        reviewActions
                    }
                    if showReviewDetails {
                        ScrollView {
                            Text(model.review?.question ?? "").font(.system(size: 11)).lineSpacing(4)
                                .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                        }.frame(height: detailsHeight(maximum: maximumDetailsHeight)).accessibilityIdentifier("reviewDetails")
                    }
                }.padding(.horizontal, 16).padding(.vertical, 10)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func displayedImage(_ image: NSImage) -> NSImage {
        switch reviewDisplay {
        case .original: return image
        case .comparison: return model.comparison ?? image
        case .match(let index): return model.matchImages.indices.contains(index) ? model.matchImages[index] ?? image : image
        }
    }

    private var displayedDimensions: String? {
        switch reviewDisplay {
        case .comparison: return nil
        case .original:
            guard let width = model.review?.candidateWidth, let height = model.review?.candidateHeight else { return nil }
            return L10n.format("image.dimensions", width, height)
        case .match(let index):
            guard let match = model.review?.matches, match.indices.contains(index) else { return nil }
            return L10n.format("image.dimensions", match[index].width, match[index].height)
        }
    }

    private func detailsHeight(maximum: CGFloat) -> CGFloat {
        min(max(44, reviewDetailsHeight.isFinite ? reviewDetailsHeight : 105), maximum)
    }

    private func reviewDetailsDivider(maximumHeight: CGFloat) -> some View {
        Capsule().fill(.secondary.opacity(0.5)).frame(width: 28, height: 3)
            .frame(maxWidth: .infinity).frame(height: 8)
            .background(Color(nsColor: .windowBackgroundColor))
            .contentShape(Rectangle())
            .onHover { hovering in
                (hovering ? NSCursor.resizeUpDown : NSCursor.arrow).set()
            }
            .gesture(DragGesture(minimumDistance: 0, coordinateSpace: .global)
                .onChanged { value in
                    if detailsDragStartHeight == nil { detailsDragStartHeight = detailsHeight(maximum: maximumHeight) }
                    reviewDetailsHeight = min(max(44, (detailsDragStartHeight ?? 105) - value.translation.height), maximumHeight)
                }
                .onEnded { _ in detailsDragStartHeight = nil })
            .accessibilityElement()
            .accessibilityLabel(L10n.string("review.resize_details"))
            .accessibilityValue(L10n.format("review.details_height", Int(detailsHeight(maximum: maximumHeight))))
            .accessibilityAdjustableAction { direction in
                switch direction {
                case .increment: reviewDetailsHeight = min(detailsHeight(maximum: maximumHeight) + 20, maximumHeight)
                case .decrement: reviewDetailsHeight = max(44, detailsHeight(maximum: maximumHeight) - 20)
                @unknown default: break
                }
            }
            .help(L10n.string("review.resize_details_help"))
            .accessibilityIdentifier("reviewDetailsDivider")
    }

    private func zoomImage(by step: CGFloat) {
        imageScale = min(4, max(1, imageScale + step))
        imageCenterRequest += 1
    }

    private var reviewActions: some View {
        HStack(spacing: 10) {
            Button(L10n.string("action.stop"), action: model.stop).keyboardShortcut(.escape, modifiers: [])
            Button(L10n.string("action.exclude")) { model.answer("exclude") }.accessibilityIdentifier("excludeCandidate").keyboardShortcut(.defaultAction)
                .disabled(model.replaceSmallerExisting)
            Button(L10n.string("action.save")) { model.answer("save") }.accessibilityIdentifier("saveCandidate").buttonStyle(.borderedProminent).keyboardShortcut("y", modifiers: [])
            Button("") { model.answer("exclude") }.keyboardShortcut("n", modifiers: []).hidden().frame(width: 0)
                .disabled(model.replaceSmallerExisting)
        }.controlSize(.large)
    }

    private var authentication: some View {
        VStack(spacing: 20) {
            Image(systemName: "person.crop.circle.badge.checkmark").font(.system(size: 52, weight: .light)).foregroundStyle(accent)
            Text(L10n.string(model.windowlessBrowserEnabled ? "authentication.windowless_title" : "authentication.title")).font(.system(size: 22, weight: .semibold))
            Text(model.review?.question ?? "").font(.system(size: 13)).lineSpacing(6).frame(maxWidth: 540).textSelection(.enabled)
            HStack(spacing: 12) {
                Button(L10n.string("action.stop"), action: model.stop).keyboardShortcut(.escape, modifiers: [])
                Button(L10n.string("action.continue")) { model.answer("continue") }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
            }.controlSize(.large)
        }.padding(36).frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var bottomBar: some View {
        HStack(spacing: 12) {
            if model.running { ProgressView().controlSize(.mini) }
            else { Image(systemName: "checkmark.circle").foregroundStyle(.secondary) }
            Text(model.status).accessibilityIdentifier("runStatus").font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
            Spacer(minLength: 8)
            if model.running && model.lastDecision != nil {
                Button(action: model.undo) {
                    Label(L10n.string("action.undo"), systemImage: "arrow.uturn.backward").font(.system(size: 11))
                }
                .buttonStyle(.borderless).keyboardShortcut("z", modifiers: .command).disabled(!model.canUndo)
                .help(L10n.string("undo.help")).accessibilityIdentifier("undoDecision")
            }
            Text(L10n.format("summary.saved", model.savedCount)).font(.system(size: 11, weight: .medium, design: .monospaced))
            Text(L10n.format("summary.excluded", model.excludedCount)).font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
        }.padding(.horizontal, 20).padding(.vertical, model.review == nil ? 14 : 8)
    }

    private var logPanel: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(L10n.string("logs.title")).font(.system(size: 11, weight: .semibold))
                Spacer()
                if let path = model.reportPath {
                    Button(L10n.string("logs.open_folder")) { NSWorkspace.shared.open(URL(fileURLWithPath: path).deletingLastPathComponent()) }.font(.system(size: 10))
                }
                Button { model.showLogs = false } label: { Image(systemName: "xmark") }.buttonStyle(.borderless)
                    .help(L10n.string("action.close")).accessibilityLabel(L10n.string("action.close"))
            }
            ScrollView {
                Text(model.logs.isEmpty ? L10n.string("logs.empty") : model.logs.joined(separator: "\n"))
                    .font(.system(size: 10, design: .monospaced)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("runLogs")
            }.frame(height: 125)
        }.padding(16).background(.background)
    }
}
