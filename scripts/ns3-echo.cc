// Offline comparison only: two simulated ns-3 nodes; no host devices or real sockets.
#include <ns3/core-module.h>
#include <ns3/csma-module.h>
#include <ns3/ethernet-header.h>
#include <ns3/internet-module.h>
#include <ns3/ping-helper.h>
#include <iostream>

using namespace ns3;

static unsigned arp = 0, ipv4 = 0;
static std::vector<std::string> frames;
static Ping::PingReport report;
static bool reported = false;

static void Count(unsigned sender, Ptr<const Packet> packet)
{
    EthernetHeader header;
    auto copy = packet->Copy();
    copy->RemoveHeader(header);
    arp += header.GetLengthType() == 0x0806;
    ipv4 += header.GetLengthType() == 0x0800;
    std::string kind = "other";
    if (header.GetLengthType() == 0x0806)
    {
        ArpHeader message;
        copy->PeekHeader(message);
        kind = message.IsRequest() ? "arp_request" : "arp_reply";
    }
    if (header.GetLengthType() == 0x0800)
        kind = "ipv4";
    frames.push_back("n" + std::to_string(sender + 1) + ":" + kind);
}

static void Record(const Ping::PingReport& result)
{
    report = result;
    reported = true;
}

int main(int argc, char** argv)
{
    if (argc != 3 || (std::string(argv[1]) != "shared" && std::string(argv[1]) != "split"))
        return 2;
    RngSeedManager::SetSeed(51001);
    RngSeedManager::SetRun(std::stoul(argv[2]));
    NodeContainer nodes;
    nodes.Create(2);
    CsmaHelper csma;
    csma.SetChannelAttribute("DataRate", StringValue("100Mbps"));
    csma.SetChannelAttribute("Delay", TimeValue(MicroSeconds(10)));
    NetDeviceContainer devices;
    if (std::string(argv[1]) == "shared")
        devices = csma.Install(nodes);
    else
    {
        devices.Add(csma.Install(nodes.Get(0)));
        devices.Add(csma.Install(nodes.Get(1)));
    }
    InternetStackHelper stack;
    stack.SetIpv6StackInstall(false);
    stack.Install(nodes);
    Ipv4AddressHelper addresses;
    addresses.SetBase("192.168.239.0", "255.255.255.0");
    auto interfaces = addresses.Assign(devices);
    for (unsigned i = 0; i < 2; ++i)
        if (!devices.Get(i)->TraceConnectWithoutContext("MacTx", MakeBoundCallback(&Count, i)))
            return 3;
    PingHelper ping(interfaces.GetAddress(1));
    ping.SetAttribute("Count", UintegerValue(2));
    ping.SetAttribute("Size", UintegerValue(56));
    ping.SetAttribute("Interval", TimeValue(Seconds(1)));
    ping.SetAttribute("VerboseMode", EnumValue(Ping::SILENT));
    auto app = ping.Install(nodes.Get(0));
    if (!app.Get(0)->TraceConnectWithoutContext("Report", MakeCallback(&Record)))
        return 4;
    app.Start(Seconds(1));
    app.Stop(Seconds(8));
    Simulator::Stop(Seconds(9));
    Simulator::Run();
    Simulator::Destroy();
    if (!reported || report.m_transmitted != 2)
        return 5;
    std::cout << "{\"attempts\":" << report.m_transmitted
              << ",\"replies\":" << report.m_received << ",\"arp_frames\":" << arp
              << ",\"ipv4_frames\":" << ipv4 << ",\"frames\":[";
    for (unsigned i = 0; i < frames.size(); ++i)
        std::cout << (i ? "," : "") << "\"" << frames[i] << "\"";
    std::cout << "]}\n";
}
