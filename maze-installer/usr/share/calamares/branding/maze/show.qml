/* Maze Linux — Calamares installation slideshow (slideshowAPI 2).
 *
 * Seven slides, each in two layers drawn by
 * maze-installer/design/calamares-slides/render.sh (edit the text in gen.py
 * there and re-render; never edit the PNGs by hand):
 *   slide-NN-bg.png                         the maze — FILLS the area, cropped if
 *                                           need be, so there is never a bar
 *   slide-NN-text.png / slide-NN-text.tr.png   the words (English / Turkish) —
 *                                           scaled to fit, so never cut off
 * Both are 1600x1025, the shape of the slideshow area (888x569) in the default
 * 1100x720 window, where they line up exactly. mipmap keeps the 2x artwork
 * sharp when it is scaled down.
 */
import QtQuick 2.15
import calamares.slideshow 1.0

Presentation {
    id: presentation

    // slideshowAPI 2: Calamares calls these when the install page is shown
    // and left. The first slide stays up until then.
    // The language is read when the install page appears — by then the user
    // has picked it on the welcome page (Calamares sets the default QLocale).
    property string suffix: ""
    function onActivate() {
        suffix = Qt.locale().name.indexOf("tr") === 0 ? ".tr" : "";
        timer.running = true;
    }
    function onLeave()    { timer.running = false; }

    Timer {
        id: timer
        interval: 12000
        running: false
        repeat: true
        onTriggered: presentation.goToNextSlide()
    }

    component MazeSlide: Slide {
        id: slide
        property string number: ""
        // The words sit on the left, where the maze fades out; both layers
        // keep to that side. Only the first slide is centred.
        property int side: Image.AlignLeft
        anchors.fill: parent

        Rectangle {
            anchors.fill: parent
            color: "#0a0a0b"
        }
        Image {
            anchors.fill: parent
            source: "slide-" + slide.number + "-bg.png"
            fillMode: Image.PreserveAspectCrop
            horizontalAlignment: slide.side
            clip: true
            smooth: true
            mipmap: true
        }
        Image {
            anchors.fill: parent
            source: "slide-" + slide.number + "-text" + presentation.suffix + ".png"
            fillMode: Image.PreserveAspectFit
            horizontalAlignment: slide.side
            smooth: true
            mipmap: true
        }
    }

    MazeSlide { number: "01"; side: Image.AlignHCenter }   // welcome
    MazeSlide { number: "02" }   // Secure Boot, LUKS, AppArmor
    MazeSlide { number: "03" }   // Maze Guard, Maze Cloak, kill switches
    MazeSlide { number: "04" }   // Haze, HazeDrop, Entropy Shield
    MazeSlide { number: "05" }   // Maze AI, local models
    MazeSlide { number: "06" }   // snapshots and rollback
    MazeSlide { number: "07" }   // updates and tools
}
