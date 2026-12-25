#include "vision.h"
#import <CoreImage/CoreImage.h>
#import <ImageIO/ImageIO.h>
#import <Vision/Vision.h>

int32_t bsfm_vision_available(void) {
    return NSClassFromString(@"VNGeneratePersonSegmentationRequest") != nil;
}

static VNImageRequestHandler *lens(NSData *data, size_t side, uint8_t *rgbx) {
    CGImageSourceRef source = CGImageSourceCreateWithData((__bridge CFDataRef)data, NULL);
    if (!source) return nil;
    NSDictionary *options = rgbx ? @{(__bridge NSString *)kCGImageSourceShouldCacheImmediately:@YES} : nil;
    CGImageRef image = CGImageSourceCreateImageAtIndex(source, 0, (__bridge CFDictionaryRef)options);
    CFRelease(source);
    if (!image) return nil;
    VNImageRequestHandler *handler = nil;
    if (CGImageGetWidth(image) == side && CGImageGetHeight(image) == side) {
        handler = [[VNImageRequestHandler alloc] initWithCGImage:image options:@{}];
        if (rgbx) {
            CGColorSpaceRef rgb = CGColorSpaceCreateDeviceRGB();
            CGContextRef ctx = CGBitmapContextCreate(rgbx, side, side, 8, side*4, rgb, (CGBitmapInfo)kCGImageAlphaNoneSkipLast);
            CGColorSpaceRelease(rgb);
            if (ctx) {
                CGContextSetInterpolationQuality(ctx, kCGInterpolationNone);
                CGContextSetBlendMode(ctx, kCGBlendModeCopy);
                CGContextDrawImage(ctx, CGRectMake(0, 0, side, side), image);
                CGContextRelease(ctx);
            } else handler = nil;
        }
    }
    CGImageRelease(image);
    return handler;
}

int32_t bsfm_vision_segment(uint32_t quality, uint32_t side, uint32_t rgba,
                           const uint8_t *image, size_t length,
                           uint8_t *rgbx, size_t pixels,
                           uint8_t *plane, size_t capacity,
                           uint32_t *size, size_t dims) {
    if (!side || side > 3840 || !image || !length || !plane || !size || dims != 2 ||
        (pixels && (!rgbx || pixels != side*side*4)) ||
        (rgba && (pixels || length != side*side*4))) return 0;
    @autoreleasepool {
        VNGeneratePersonSegmentationRequest *request = [VNGeneratePersonSegmentationRequest new];
        switch (quality) {
            case 0: request.qualityLevel = VNGeneratePersonSegmentationRequestQualityLevelAccurate; break;
            case 1: request.qualityLevel = VNGeneratePersonSegmentationRequestQualityLevelBalanced; break;
            case 2: request.qualityLevel = VNGeneratePersonSegmentationRequestQualityLevelFast; break;
            default: return 0;
        }
        request.outputPixelFormat = kCVPixelFormatType_OneComponent8;
        NSData *data = [NSData dataWithBytes:image length:length];
        VNImageRequestHandler *handler;
        if (rgba) {
            CGColorSpaceRef rgb = CGColorSpaceCreateDeviceRGB();
            CIImage *bitmap = [CIImage imageWithBitmapData:data bytesPerRow:side*4
                size:CGSizeMake(side, side) format:kCIFormatRGBA8 colorSpace:rgb];
            CGColorSpaceRelease(rgb);
            if (!bitmap) return 0;
            handler = [[VNImageRequestHandler alloc] initWithCIImage:bitmap options:@{}];
        } else {
            handler = lens(data, side, pixels ? rgbx : NULL);
        }
        if (![handler performRequests:@[request] error:nil]) return 0;
        CVPixelBufferRef mask = request.results.firstObject.pixelBuffer;
        if (!mask || CVPixelBufferGetPixelFormatType(mask) != kCVPixelFormatType_OneComponent8 ||
            CVPixelBufferLockBaseAddress(mask, kCVPixelBufferLock_ReadOnly) != kCVReturnSuccess) return 0;
        const uint8_t *base = CVPixelBufferGetBaseAddress(mask);
        size_t w = CVPixelBufferGetWidth(mask), h = CVPixelBufferGetHeight(mask);
        size_t stride = CVPixelBufferGetBytesPerRow(mask);
        int ok = base && w && h && w <= stride && w <= capacity/h && stride <= SIZE_MAX/h;
        if (ok) {
            size[0] = (uint32_t)w;
            size[1] = (uint32_t)h;
            for (size_t y = 0; y < h; ++y) memcpy(plane+y*w, base+y*stride, w);
        }
        CVPixelBufferUnlockBaseAddress(mask, kCVPixelBufferLock_ReadOnly);
        return ok;
    }
}
