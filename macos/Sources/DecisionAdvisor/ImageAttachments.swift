import AppKit
import SwiftUI
import UniformTypeIdentifiers

// MARK: - Encoding

/// 把图片缩放到长边不超过 `maxDimension`、压成 JPEG 后转 base64，控制上传体积。
enum ImageAttachmentEncoder {
    static let maxDimension: CGFloat = 1568
    static let jpegQuality: CGFloat = 0.82

    static func encode(fileURL: URL) -> ChatImageAttachment? {
        guard let image = NSImage(contentsOf: fileURL) else { return nil }
        return encode(image: image)
    }

    static func encode(image: NSImage) -> ChatImageAttachment? {
        guard let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return nil }
        let w = CGFloat(cg.width), h = CGFloat(cg.height)
        guard w > 0, h > 0 else { return nil }
        let scale = min(1, maxDimension / max(w, h))
        let target = NSSize(width: (w * scale).rounded(), height: (h * scale).rounded())

        guard let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: Int(target.width),
            pixelsHigh: Int(target.height),
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 0,
            bitsPerPixel: 0
        ) else { return nil }
        rep.size = target

        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        NSGraphicsContext.current?.imageInterpolation = .high
        // JPEG has no alpha: paint white under transparent screenshots / PNGs.
        NSColor.white.setFill()
        NSRect(origin: .zero, size: target).fill()
        NSImage(cgImage: cg, size: NSSize(width: w, height: h))
            .draw(in: NSRect(origin: .zero, size: target), from: .zero, operation: .sourceOver, fraction: 1)
        NSGraphicsContext.restoreGraphicsState()

        guard let data = rep.representation(using: .jpeg, properties: [.compressionFactor: jpegQuality]) else {
            return nil
        }
        return ChatImageAttachment(mediaType: "image/jpeg", data: data.base64EncodedString())
    }

    /// 剪贴板中的图片：优先取图片文件，其次取位图数据（截图、从网页复制的图）。
    static func images(from pasteboard: NSPasteboard) -> [ChatImageAttachment] {
        let fileOptions: [NSPasteboard.ReadingOptionKey: Any] = [
            .urlReadingFileURLsOnly: true,
            .urlReadingContentsConformToTypes: [UTType.image.identifier],
        ]
        if let urls = pasteboard.readObjects(forClasses: [NSURL.self], options: fileOptions) as? [URL], !urls.isEmpty {
            return urls.compactMap { encode(fileURL: $0) }
        }
        // Plain text wins when both are present (e.g. copying from a web page or a rich editor).
        if pasteboard.string(forType: .string)?.isEmpty == false {
            return []
        }
        if let images = pasteboard.readObjects(forClasses: [NSImage.self]) as? [NSImage], !images.isEmpty {
            return images.compactMap { encode(image: $0) }
        }
        return []
    }
}

/// 处理拖放进输入框的图片文件或图片数据。
enum ImageAttachmentLoader {
    @MainActor
    static func load(from providers: [NSItemProvider], completion: @escaping @MainActor ([ChatImageAttachment]) -> Void) {
        Task { @MainActor in
            var results: [ChatImageAttachment] = []
            for provider in providers {
                if let attachment = await loadOne(provider) {
                    results.append(attachment)
                }
            }
            if !results.isEmpty { completion(results) }
        }
    }

    @MainActor
    private static func loadOne(_ provider: NSItemProvider) async -> ChatImageAttachment? {
        if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
            let url: URL? = await withCheckedContinuation { cont in
                _ = provider.loadObject(ofClass: URL.self) { url, _ in cont.resume(returning: url) }
            }
            if let url, let type = UTType(filenameExtension: url.pathExtension), type.conforms(to: .image) {
                return await Task.detached { ImageAttachmentEncoder.encode(fileURL: url) }.value
            }
            return nil
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.image.identifier) {
            let data: Data? = await withCheckedContinuation { cont in
                _ = provider.loadDataRepresentation(forTypeIdentifier: UTType.image.identifier) { data, _ in
                    cont.resume(returning: data)
                }
            }
            guard let data, let image = NSImage(data: data) else { return nil }
            return ImageAttachmentEncoder.encode(image: image)
        }
        return nil
    }
}

// MARK: - Decoding cache

@MainActor
enum AttachmentImageCache {
    private static let cache = NSCache<NSString, NSImage>()

    static func image(for attachment: ChatImageAttachment) -> NSImage? {
        let key = "\(attachment.data.count)-\(attachment.data.prefix(64))-\(attachment.data.suffix(64))" as NSString
        if let hit = cache.object(forKey: key) { return hit }
        guard let data = Data(base64Encoded: attachment.data), let image = NSImage(data: data) else { return nil }
        cache.setObject(image, forKey: key)
        return image
    }

    /// 写到临时文件后用系统默认的图片查看器打开。
    static func openInViewer(_ attachment: ChatImageAttachment) {
        guard let data = Data(base64Encoded: attachment.data) else { return }
        let ext = attachment.mediaType == "image/png" ? "png" : "jpg"
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("decision-image-\(attachment.id).\(ext)")
        do {
            try data.write(to: url, options: .atomic)
            NSWorkspace.shared.open(url)
        } catch {}
    }
}

// MARK: - Composer thumbnails

struct ComposerAttachmentStrip: View {
    let images: [ChatImageAttachment]
    let onRemove: (String) -> Void

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(images) { img in
                    ComposerThumbnail(attachment: img) { onRemove(img.id) }
                }
            }
            .padding(.vertical, 2)
        }
        .frame(height: 68)
    }
}

private struct ComposerThumbnail: View {
    let attachment: ChatImageAttachment
    let onRemove: () -> Void
    @State private var isHovering = false

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Group {
                if let image = AttachmentImageCache.image(for: attachment) {
                    Image(nsImage: image)
                        .resizable()
                        .aspectRatio(contentMode: .fill)
                } else {
                    Theme.surfaceSubtle
                        .overlay(Image(systemName: "photo").foregroundStyle(Theme.textTertiary))
                }
            }
            .frame(width: 64, height: 64)
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .strokeBorder(Theme.borderSubtle, lineWidth: 0.5)
            )
            .onTapGesture { AttachmentImageCache.openInViewer(attachment) }

            Button(action: onRemove) {
                Image(systemName: "xmark")
                    .font(.system(size: 8.5, weight: .bold))
                    .foregroundStyle(.white)
                    .frame(width: 18, height: 18)
                    .background(Circle().fill(Color.black.opacity(0.62)))
            }
            .buttonStyle(.plain)
            .offset(x: 5, y: -5)
            .opacity(isHovering ? 1 : 0.85)
            .help("移除图片")
        }
        .padding(.top, 5)
        .padding(.trailing, 5)
        .onHover { isHovering = $0 }
    }
}

// MARK: - Images inside a sent message

struct MessageImageGrid: View {
    let images: [ChatImageAttachment]

    private var side: CGFloat { images.count == 1 ? 220 : 120 }

    var body: some View {
        let columns = Array(repeating: GridItem(.fixed(side), spacing: 6), count: min(images.count, 3))
        LazyVGrid(columns: columns, alignment: .trailing, spacing: 6) {
            ForEach(images) { img in
                Group {
                    if let image = AttachmentImageCache.image(for: img) {
                        Image(nsImage: image)
                            .resizable()
                            .aspectRatio(contentMode: .fill)
                    } else {
                        Theme.surfaceSubtle
                            .overlay(Image(systemName: "photo").foregroundStyle(Theme.textTertiary))
                    }
                }
                .frame(width: side, height: images.count == 1 ? nil : side)
                .frame(maxHeight: images.count == 1 ? 260 : side)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .strokeBorder(Theme.borderSubtle, lineWidth: 0.5)
                )
                .contentShape(Rectangle())
                .onTapGesture { AttachmentImageCache.openInViewer(img) }
                .help("点击查看原图")
            }
        }
        .fixedSize(horizontal: true, vertical: false)
    }
}
