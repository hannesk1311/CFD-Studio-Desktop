// Nur für die Windows-Fassung: Compiler ab GCC 13 verlangen std::ios_base_library_init() aus libstdc++-6.dll.
// Das OpenFOAM-Paket v2606 bringt die Fassung von GCC 9.2 mit, dort gibt es das Symbol noch nicht. Die alte
// Bibliothek richtet die Ausgabeströme über std::ios_base::Init ein; dasselbe geschieht hier beim Laden.
#include <ios>

static std::ios_base::Init cfdsStreams;

namespace std
{
    void ios_base_library_init() {}
}
