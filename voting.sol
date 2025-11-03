// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

/**
 * @title Voting Contract for Kenyan Elections
 * @dev Implements a secure blockchain-based voting system for Governor, MP, and MCA positions
 * @notice This contract supports hierarchical voting (County -> Constituency -> Ward)
 */
contract Voting {

    // Struct to represent a candidate
    struct Candidate {
        uint256 id;
        string name;
        string position;      // Governor, MP, MCA
        string county;
        string constituency;  // Empty for Governor
        string ward;          // Empty for Governor and MP
        uint256 voteCount;
        bool exists;
    }

    // Struct to track voter's voting status per position
    struct VoterStatus {
        bool hasVotedGovernor;
        bool hasVotedMP;
        bool hasVotedMCA;
        mapping(string => bool) votedForPosition; // position => hasVoted
    }

    // State variables
    address public admin;
    uint256 public candidatesCount;

    // Mappings
    mapping(uint256 => Candidate) public candidates;
    mapping(address => VoterStatus) public voters;
    mapping(address => mapping(string => bool)) public hasVotedForPosition;

    // Events
    event CandidateAdded(
        uint256 indexed candidateId,
        string name,
        string position,
        string county,
        string constituency,
        string ward
    );

    event VoteCast(
        address indexed voter,
        uint256 indexed candidateId,
        string position,
        uint256 timestamp
    );

    event AdminTransferred(address indexed previousAdmin, address indexed newAdmin);

    // Modifiers
    modifier onlyAdmin() {
        require(msg.sender == admin, "Only admin can perform this action");
        _;
    }

    modifier validCandidate(uint256 _candidateId) {
        require(_candidateId > 0 && _candidateId <= candidatesCount, "Invalid candidate ID");
        require(candidates[_candidateId].exists, "Candidate does not exist");
        _;
    }

    modifier hasNotVotedForPosition(string memory _position) {
        require(!hasVotedForPosition[msg.sender][_position], "You have already voted for this position");
        _;
    }

    /**
     * @dev Constructor sets the contract deployer as admin
     */
    constructor() {
        admin = msg.sender;
        candidatesCount = 0;
    }

    /**
     * @dev Add a new candidate to the election
     * @param _name Candidate's full name
     * @param _position Election position (Governor, MP, MCA)
     * @param _county County name
     * @param _constituency Constituency name (empty string for Governor)
     * @param _ward Ward name (empty string for Governor and MP)
     */
    function addCandidate(
        string memory _name,
        string memory _position,
        string memory _county,
        string memory _constituency,
        string memory _ward
    ) public onlyAdmin {
        require(bytes(_name).length > 0, "Candidate name cannot be empty");
        require(bytes(_position).length > 0, "Position cannot be empty");
        require(bytes(_county).length > 0, "County cannot be empty");

        // Validate position-specific requirements
        if (keccak256(bytes(_position)) == keccak256(bytes("Governor"))) {
            // Governor only needs county
            require(bytes(_constituency).length == 0 ||
                    keccak256(bytes(_constituency)) == keccak256(bytes("")),
                    "Governor should not have constituency");
            require(bytes(_ward).length == 0 ||
                    keccak256(bytes(_ward)) == keccak256(bytes("")),
                    "Governor should not have ward");
        } else if (keccak256(bytes(_position)) == keccak256(bytes("MP"))) {
            // MP needs county and constituency
            require(bytes(_constituency).length > 0, "MP must have constituency");
            require(bytes(_ward).length == 0 ||
                    keccak256(bytes(_ward)) == keccak256(bytes("")),
                    "MP should not have ward");
        } else if (keccak256(bytes(_position)) == keccak256(bytes("MCA"))) {
            // MCA needs county, constituency, and ward
            require(bytes(_constituency).length > 0, "MCA must have constituency");
            require(bytes(_ward).length > 0, "MCA must have ward");
        }

        candidatesCount++;

        candidates[candidatesCount] = Candidate({
            id: candidatesCount,
            name: _name,
            position: _position,
            county: _county,
            constituency: _constituency,
            ward: _ward,
            voteCount: 0,
            exists: true
        });

        emit CandidateAdded(
            candidatesCount,
            _name,
            _position,
            _county,
            _constituency,
            _ward
        );
    }

    /**
     * @dev Cast a vote for a candidate
     * @param _candidateId The ID of the candidate to vote for
     */
    function vote(uint256 _candidateId)
        public
        validCandidate(_candidateId)
    {
        Candidate storage candidate = candidates[_candidateId];

        // Check if voter has already voted for this position
        require(
            !hasVotedForPosition[msg.sender][candidate.position],
            "You have already voted for this position"
        );

        // Record the vote
        candidate.voteCount++;
        hasVotedForPosition[msg.sender][candidate.position] = true;

        // Update specific position flags for quick lookup
        if (keccak256(bytes(candidate.position)) == keccak256(bytes("Governor"))) {
            voters[msg.sender].hasVotedGovernor = true;
        } else if (keccak256(bytes(candidate.position)) == keccak256(bytes("MP"))) {
            voters[msg.sender].hasVotedMP = true;
        } else if (keccak256(bytes(candidate.position)) == keccak256(bytes("MCA"))) {
            voters[msg.sender].hasVotedMCA = true;
        }

        emit VoteCast(msg.sender, _candidateId, candidate.position, block.timestamp);
    }

    /**
     * @dev Get candidate details
     * @param _candidateId The ID of the candidate
     * @return Tuple containing candidate information
     */
    function getCandidate(uint256 _candidateId)
        public
        view
        validCandidate(_candidateId)
        returns (
            uint256,
            string memory,
            string memory,
            string memory,
            string memory,
            string memory,
            uint256
        )
    {
        Candidate memory c = candidates[_candidateId];
        return (
            c.id,
            c.name,
            c.position,
            c.county,
            c.constituency,
            c.ward,
            c.voteCount
        );
    }

    /**
     * @dev Get total number of candidates
     * @return The total count of candidates
     */
    function getCandidatesCount() public view returns (uint256) {
        return candidatesCount;
    }

    /**
     * @dev Check if a voter has voted for a specific position
     * @param _voter Address of the voter
     * @param _position The position to check
     * @return Boolean indicating if voter has voted for the position
     */
    function hasVotedFor(address _voter, string memory _position)
        public
        view
        returns (bool)
    {
        return hasVotedForPosition[_voter][_position];
    }

    /**
     * @dev Check voter's voting status for all positions
     * @param _voter Address of the voter
     * @return hasVotedGovernor Whether voted for Governor
     * @return hasVotedMP Whether voted for MP
     * @return hasVotedMCA Whether voted for MCA
     */
    function getVoterStatus(address _voter)
        public
        view
        returns (bool hasVotedGovernor, bool hasVotedMP, bool hasVotedMCA)
    {
        VoterStatus storage status = voters[_voter];
        return (
            status.hasVotedGovernor,
            status.hasVotedMP,
            status.hasVotedMCA
        );
    }

    /**
     * @dev Get vote count for a specific candidate
     * @param _candidateId The ID of the candidate
     * @return The number of votes the candidate has received
     */
    function getVoteCount(uint256 _candidateId)
        public
        view
        validCandidate(_candidateId)
        returns (uint256)
    {
        return candidates[_candidateId].voteCount;
    }

    /**
     * @dev Get all candidates for a specific position and location
     * @param _position The position to filter by
     * @param _county The county to filter by
     * @return Array of candidate IDs matching the criteria
     */
    function getCandidatesByPosition(
        string memory _position,
        string memory _county
    ) public view returns (uint256[] memory) {
        uint256[] memory tempIds = new uint256[](candidatesCount);
        uint256 count = 0;

        for (uint256 i = 1; i <= candidatesCount; i++) {
            if (candidates[i].exists &&
                keccak256(bytes(candidates[i].position)) == keccak256(bytes(_position)) &&
                keccak256(bytes(candidates[i].county)) == keccak256(bytes(_county))) {
                tempIds[count] = i;
                count++;
            }
        }

        // Create array with exact size
        uint256[] memory result = new uint256[](count);
        for (uint256 i = 0; i < count; i++) {
            result[i] = tempIds[i];
        }

        return result;
    }

    /**
     * @dev Transfer admin rights to a new address
     * @param _newAdmin Address of the new admin
     */
    function transferAdmin(address _newAdmin) public onlyAdmin {
        require(_newAdmin != address(0), "New admin cannot be zero address");
        require(_newAdmin != admin, "New admin cannot be current admin");

        address previousAdmin = admin;
        admin = _newAdmin;

        emit AdminTransferred(previousAdmin, _newAdmin);
    }

    /**
     * @dev Reset election (admin only) - for testing purposes
     * @notice This function resets all vote counts but keeps candidates
     */
    function resetElection() public onlyAdmin {
        // Reset all candidate vote counts
        for (uint256 i = 1; i <= candidatesCount; i++) {
            if (candidates[i].exists) {
                candidates[i].voteCount = 0;
            }
        }

        // Note: Voter status reset must be done off-chain or through separate function
        // due to gas limitations with mapping iterations
    }

    /**
     * @dev Remove a candidate (admin only)
     * @param _candidateId The ID of the candidate to remove
     */
    function removeCandidate(uint256 _candidateId)
        public
        onlyAdmin
        validCandidate(_candidateId)
    {
        candidates[_candidateId].exists = false;
    }

    /**
     * @dev Get the current admin address
     * @return The address of the current admin
     */
    function getAdmin() public view returns (address) {
        return admin;
    }
}